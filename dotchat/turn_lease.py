"""Fence writers across worktrees and independent Dot Chat data directories.

The room remains the durable task journal. A single SQLite row in the common
Git directory grants permission to publish, never permission to repeat a call.
An expired worker loses that permission. The owning room must reconcile or
cancel before a different task can take over.
"""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time


TURN_SECONDS = 45 * 60


def _digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def _owner(room):
    return _digest(os.path.normcase(str(Path(room.store.home).resolve())), room.id)


def _identity(room, task):
    return _owner(room), _digest(task.get("request_key") or task["issue_id"])


def _contract(task):
    return _digest(task["issue_id"], task["branch_ref"], task.get("target"), task.get("path"),
                   task["allowed_paths"], task["criteria"], task["implementer"]["agent_id"],
                   task["reviewer"]["agent_id"], task.get("max_attempts"))


def _scope(task, run):
    return _digest(_contract(task), task["phase"], task["head_sha"], task.get("base_sha"),
                   task.get("create_path"), run["actor_id"], run["sha"], run["phase"])


def _path(room):
    return Path(room.d["common"]) / "dotchat-turn.sqlite"


@contextmanager
def _transaction(room):
    # Never hold this transaction while calling services, testing, or waiting on Git.
    with closing(sqlite3.connect(_path(room), timeout=5)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS slot (
            id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT, request TEXT, generation INTEGER NOT NULL,
            run TEXT, scope TEXT, expires INTEGER)""")
        db.execute("INSERT OR IGNORE INTO slot(id,generation) VALUES(1,0)")
        yield db


def occupied(room):
    if not room.d.get("common") or not _path(room).exists():
        return False
    with _transaction(room) as db:
        _recover_release(db, room)
        return bool(db.execute("SELECT owner FROM slot").fetchone()[0])


def _recover_release(db, room):
    """Crash after saving the final room receipt but before releasing the slot."""
    owner, key = db.execute("SELECT owner,request FROM slot").fetchone()
    pc = room.d.get("paperclip") or {}
    if not owner or pc.get("active_task") or owner != _owner(room):
        return
    for archived in reversed(pc.get("history") or []):
        if (archived.get("state") in ("closed", "cancelled") and archived.get("issue_id")
                and _identity(room, archived)[1] == key):
            _release(db, owner, key)
            break


def _claim(db, owner, request):
    current, key = db.execute("SELECT owner,request FROM slot").fetchone()
    if current and (current, key) != (owner, request):
        raise ValueError("Ya hay una mejora reservada en otra sala o sesión de este repositorio. "
                         "Reconcilia o cancela allí antes de abrir otra.")
    if not current:
        db.execute("UPDATE slot SET owner=?, request=?, generation=generation+1", (owner, request))


def claim_task(room, task):
    with _transaction(room) as db:
        _recover_release(db, room)
        _claim(db, *_identity(room, task))


@contextmanager
def opening(room, request_key):
    task = {"request_key": request_key}
    claim_task(room, task)
    try:
        yield
    except Exception:
        # No worker was dispatched. A delayed creation is reconciled by request_key.
        if not room.d["paperclip"].get("active_task"):
            release_task(room, task)
        raise


def _release(db, owner, key):
    db.execute("""UPDATE slot SET owner=NULL, request=NULL, run=NULL, scope=NULL,
                expires=NULL, generation=generation+1 WHERE owner=? AND request=?""", (owner, key))


def release_task(room, task):
    with _transaction(room) as db:
        _release(db, *_identity(room, task))


def reserve(room, task, run):
    """Issue a new generation only to the owner of the single task journal."""
    contract = _contract(task)
    if (task.get("turn_contract", contract) != contract or
            any(entry.get("reviewer_id", task["reviewer"]["agent_id"]) != task["reviewer"]["agent_id"]
                for entry in task.get("rejections") or [])):
        raise ValueError("Han cambiado las reglas, el equipo responsable o el alcance del encargo.")
    expires = int(time.time()) + TURN_SECONDS
    with _transaction(room) as db:
        _claim(db, *_identity(room, task))
        db.execute("UPDATE slot SET generation=generation+1, run=?, scope=?, expires=?",
                   (run["run_id"], _scope(task, run), expires))
        generation = db.execute("SELECT generation FROM slot").fetchone()[0]
    task["turn_contract"] = contract
    run.update(lease_generation=generation, lease_expires=expires)


def current(room, task, run, *, published=False):
    if not run.get("lease_generation"):
        # A pre-upgrade turn can be reconciled, but cannot supersede a newer task.
        claim_task(room, task)
        return True
    with _transaction(room) as db:
        result = db.execute("""SELECT expires FROM slot WHERE owner=? AND request=? AND
                             generation=? AND run=? AND scope=?""",
                            (*_identity(room, task), run["lease_generation"], run["run_id"],
                             _scope(task, run))).fetchone()
    return bool(result and (published or result[0] > time.time()))


def revoke(room, task, run):
    if not run.get("lease_generation"):
        return
    with _transaction(room) as db:
        db.execute("""UPDATE slot SET run=NULL, scope=NULL, expires=NULL, generation=generation+1
                    WHERE owner=? AND request=? AND generation=? AND run=?""",
                   (*_identity(room, task), run["lease_generation"], run["run_id"]))
