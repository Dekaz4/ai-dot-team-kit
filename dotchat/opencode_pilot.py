"""Local OpenCode execute turns. Paperclip owns the assignment and Git owns the published revision."""
import hashlib
import json
import threading
from functools import partial

from . import memory, opencode_executor, opencode_settings, turn_lease, workspec
from . import paperclip_engine as engine
from .gitops import git, source, valid_relpath
from .hermes import CandidateTestFailure
from .paperclip import PaperclipClient, PaperclipError
from .store import check, safe


class Worker:
    def __init__(self, room, issue_id, run_id):
        self.room = room
        self.issue_id = issue_id
        self.run_id = run_id
        self.cancel = threading.Event()
        self.done = threading.Event()


# Accessed with the repo lock for the corresponding common directory.
_workers = {}


def winding_down(room):
    return room.d["common"] in _workers


def owns_task(room, task):
    worker = _workers.get(room.d["common"])
    return bool(worker and worker.room is room and worker.issue_id == task["issue_id"])


def check_available(room):
    check(not getattr(room.store, "_closing_opencode", False), "Dot Chat se está cerrando.")
    check(not winding_down(room), "El ejecutor anterior aún está terminando.")


def reserve(room, task, run, options):
    run.update(executor="opencode", session_scope=options["session_scope"], route_model=options["model"])
    engine._note_attempt(task, run, state="running", effective_model=options["model"])
    room.save()
    worker = Worker(room, task["issue_id"], run["run_id"])
    _workers[room.d["common"]] = worker
    return worker


def _is_current(room, task, run):
    return (engine._current_turn(room, task, run) and task.get("phase") == "execute"
            and task["head_sha"] == run["sha"])


def _check_consent(room, run):
    check(opencode_settings.is_enabled(room) and opencode_settings.session_scope(room) == run["session_scope"],
          "La autorización de NVIDIA Build ha cambiado.")


def _inputs(room, task, run, options):
    paths = task.get("allowed_paths") or [task["path"]]
    check(0 < len(paths) <= 5 and all(valid_relpath(p) for p in paths), "Alcance de OpenCode inválido.")
    files = {}
    for path in paths:
        if task.get("create_path") and run["sha"] == task["base_sha"] and not git(room.root, "ls-tree", run["sha"], "--", path):
            files[path] = None
        else:
            files[path] = source(room.root, run["sha"], path)
            if files[path].strip():
                safe(files[path], max_len=96000)
    # The assignment and criteria are the explicit task scope. Message history and memory are opt-ins.
    prompt = {"objective": task["title"], "criteria": task["criteria"], "base_sha": run["sha"]}
    strategy = run["strategy"]
    if strategy.startswith("minimal"):
        prompt["criteria"] = ["Crear una base mínima ejecutable con una interacción o función real para ampliarla en la siguiente etapa."]
    elif strategy.startswith("expand"):
        prompt["criteria"] = (task.get("stage_groups") or [task["criteria"]])[0]
        prompt["stage_instruction"] = "Amplía la base existente con cambios localizados y conserva las funcionalidades anteriores."
    prompt["delivery_stage"] = task.get("creation_stage") or "execute"
    scope = options["data_scope"]
    previous = task.get("opencode_test_failure")
    if previous and previous["head_sha"] == run["sha"]:
        # A structured failing assertion is evidence for this task, never an independent verdict.
        prompt["test_failure"] = {key: previous[key] for key in ("stage", "test_name", "detail")}
    if scope["messages"] and task.get("last_feedback"):
        prompt["review_feedback"] = task["last_feedback"]
    if scope["memory"]:
        bundle = memory.build_context_bundle(room.store, room.id, task["implementer"])
        prompt["memory"] = workspec.filter_relevant_memories(bundle, paths, task["title"], max_items=3)
    return files, safe(json.dumps(prompt, ensure_ascii=False), max_len=32000)


def _session_dir(room, task, run):
    identity = [room.d["common"], room.id, run["actor_id"], task["issue_id"], run["route_model"],
                run["session_scope"], sorted(task["allowed_paths"])]
    key = hashlib.sha256(json.dumps(identity, ensure_ascii=True).encode()).hexdigest()
    return room.store.home / "opencode-sessions" / key


def _ref(room, task):
    return git(room.root, "for-each-ref", "--format=%(objectname)", task["branch_ref"])


def _record(room, task, run, journal):
    applied = journal["applied"]
    model = run["route_model"]
    if journal.get("session_id") and run["session_scope"] == opencode_settings.session_scope(room):
        opencode_settings.remember_session(room, task, run["actor_id"], model, journal["session_id"], applied["sha"])
    task["opencode_handoff"] = run["run_id"]
    task.pop("opencode_test_failure", None)
    engine._note_attempt(task, run, state="applied", outcome="checkpoint" if
                         task.get("creation_stage") == "minimal" or len(task.get("stage_groups") or []) > 1 else "delivery")
    result = engine._record_delivery(room, task, run["run_id"], {"text": journal["summary"]}, applied, model)
    room.save()
    return result


def _notify(room, task, pclient):
    run_id = task.get("opencode_handoff")
    if run_id and engine._flush_run_evidence(room, pclient):
        with engine._repo_lock(room.d["common"]):
            if task.get("opencode_handoff") == run_id:
                task.pop("opencode_handoff")
                room.save()


def execute(room, task, run, worker, options, pclient, test_command):
    common = room.d["common"]
    lock = engine._repo_lock(common)
    run_id = run["run_id"]
    try:
        files, prompt = _inputs(room, task, run, options)
        if worker.cancel.is_set():
            return {"accepted": False, "reason": "revoked"}
        flags = {"room_id": room.id} if isinstance(pclient, PaperclipClient) else {}
        pclient.claim_issue(task["issue_id"], run["actor_id"], run_id, "execute", **flags)
        if worker.cancel.is_set():
            return {"accepted": False, "reason": "revoked"}
        pclient.start_run(task["issue_id"], agent_id=run["actor_id"], run_id=run_id, phase="execute",
                          idempotency_key=run["idempotency_key"], payload={"path": task["path"], "base_sha": run["sha"]})
        with lock:
            if not _is_current(room, task, run):
                return {"accepted": False, "reason": "revoked"}
            _check_consent(room, run)
            engine._note_attempt(task, run, coordinator_acknowledged=True)
            room.save()
            session = opencode_settings.resume_session(room, task, run["actor_id"], options["model"])
            room.event("Sistema", f"Turno OpenCode reservado para {run['actor_name']} con {options['model']}.",
                       key="oc-execute-" + run_id, engine="paperclip")

        resp = opencode_executor.run_execute(
            run_id=run_id, files=files, prompt=prompt, model=options["model"], api_key=options["api_key"],
            binary_path=options["binary_path"], timeout_seconds=options["timeout_seconds"],
            session_id=session, session_dir=_session_dir(room, task, run), cancel_event=worker.cancel,
            edit_only_path=task["path"] if run["strategy"].startswith("expand") else None,
        )
        with lock:
            engine.record_run_cost(room, run_id, resp.get("usage"), model=options["model"])
            room.save()
        if worker.cancel.is_set():
            return {"accepted": False, "reason": "revoked"}
        check(resp.get("finish_reason") == "stop", "OpenCode devolvió una respuesta incompleta.")
        payload = engine._extract_json_object(resp["text"])
        check(payload.get("base_sha", run["sha"]) == run["sha"], "OpenCode devolvió un parche para otra versión.")
        changes = payload.get("changes")
        check(isinstance(changes, list) and 0 < len(changes) <= len(files), "OpenCode no entregó un cambio válido.")
        check(all(isinstance(c, dict) and c.get("path") in files and isinstance(c.get("content"), str)
                  for c in changes), "OpenCode devolvió un cambio fuera de alcance.")
        for change in changes:
            if change["content"].strip():
                safe(change["content"], max_len=96000)
        test_runner = partial(opencode_executor.run_test_command, cancel_event=worker.cancel)
        applied = engine._prepare_delivery(room, task, run_id, {"changes": changes}, test_command,
                                           publish=False, test_runner=test_runner)
        with lock:
            if not _is_current(room, task, run):
                return {"accepted": False, "reason": "revoked"}
            _check_consent(room, run)
            old_ref = _ref(room, task)
            check(old_ref == run["sha"] or (not old_ref and run["sha"] == task["base_sha"]),
                  "La rama de la tarea ha cambiado durante el turno.")
            tests = applied.get("tests") or applied["smoke"]
            journal = {"applied": applied, "session_id": resp.get("session_id"),
                       "summary": str(tests["summary"])[:1200]}
            # Write ahead of CAS so process death between Git and SQLite is recoverable without a second commit.
            run["candidate"] = journal
            room.save()
            git(room.root, "update-ref", task["branch_ref"], applied["sha"], old_ref or "0" * len(run["sha"]))
            result = _record(room, task, run, journal)
        _notify(room, task, pclient)
        return result
    except (ValueError, OSError, PaperclipError, opencode_executor.ExecutorError) as exc:
        with lock:
            if not _is_current(room, task, run):
                return {"accepted": False, "reason": "revoked"}
            if run.get("candidate"):
                return {"uncertain": True, "run_id": run_id, "task": task}
            if isinstance(exc, CandidateTestFailure):
                failure = {"stage": exc.stage, "test_name": exc.test_name, "detail": exc.detail,
                           "head_sha": run["sha"], "run_id": run_id}
                state = "retry_pending" if task["attempts"] < task["max_attempts"] else "blocked"
                engine._note_attempt(task, run, state="discarded", outcome="test_failure")
                task.update(state=state, active_run=None, opencode_test_failure=failure, last_error=str(exc))
                opencode_settings.remember_session(room, task, run["actor_id"], options["model"],
                                                   resp.get("session_id"), run["sha"])
                room.save()
                engine.emit_evidence_message(
                    room, "Pruebas", f"Falló {exc.test_name} ({exc.stage}): {exc.detail}",
                    kind="test_failure", evidence=failure, key="oc-test-failure-" + run_id,
                    revision=run["sha"],
                )
                return {"accepted": False, "reason": "test_failure", "evidence": failure, "task": task}
            reason = getattr(exc, "kind", "invalid_result")
            engine._note_attempt(task, run, state="discarded", outcome=reason)
            if reason in ("format", "incomplete", "output"):
                return engine._retry_incomplete_execution(room, task, run_id, str(exc))
            task.update(state="blocked", active_run=None, last_error=str(exc))
            room.save()
            room.event("Sistema", f"Turno OpenCode detenido: {exc}", engine="paperclip", key="oc-failure-" + run_id)
            return {"accepted": False, "reason": reason, "error": str(exc), "task": task}
    finally:
        try:
            if worker.cancel.is_set():
                _cancel_remote(room, task, run_id, pclient)
        finally:
            with lock:
                _workers.pop(common, None)
                worker.done.set()


def _cancel_remote(room, task, run_id, pclient):
    if not isinstance(pclient, PaperclipClient) and run_id in engine._pc(room)["revoked_runs"]:
        try:
            pclient.cancel_run(run_id, reason="Turno local revocado")
        except PaperclipError:
            pass
    engine._flush_run_evidence(room, pclient)


def pause(room, task, reason, pclient):
    """Caller owns the repo lock. Persist revocation before signalling the worker."""
    run = task.get("active_run") or {}
    journal = run.get("candidate")
    if journal and _ref(room, task) == journal["applied"]["sha"]:
        # Recovery may reach pause before a poll. A commit published before the pause keeps its receipt.
        _record(room, task, run, journal)
    run_id = (task.get("active_run") or {}).get("run_id")
    if run_id:
        turn_lease.revoke(room, task, run)
        revoked = engine._pc(room).setdefault("revoked_runs", [])
        if run_id not in revoked:
            revoked.append(run_id)
        engine._note_attempt(task, task["active_run"], state="revoked")
    task.update(state="paused", active_run=None, pause_reason=reason)
    engine._queue_run_evidence(engine._pc(room), task["issue_id"], f"pause-{run_id or engine.uid()}",
                               {"state": "paused", "reason": reason})
    room.save()
    worker = _workers.get(room.d["common"])
    if worker:
        worker.cancel.set()
    message = ("Mejora pausada. Turno OpenCode revocado." if run_id
               else "Mejora pausada tras la entrega. Se conserva el commit para revisar.")
    room.event("Sistema", message, engine="paperclip", key="oc-paused-" + (run_id or task["head_sha"]))
    return {"paused": True, "revoked_run": run_id, "task": task}


def reconcile(room, pclient=None):
    lock = engine._repo_lock(room.d["common"])
    interrupted = None
    with lock:
        task = engine._pc(room).get("active_task")
        if not task:
            return None
        run = task.get("active_run") or {}
        if run.get("executor") == "opencode":
            if winding_down(room):
                return {"status": "running", "run_id": run["run_id"]}
            journal = run.get("candidate")
            if journal and _ref(room, task) == journal["applied"]["sha"]:
                if not engine._current_turn(room, task, run, published=True):
                    return engine._revoked(run)
                _record(room, task, run, journal)
            else:
                # The process died or publication was interrupted. Only a deliberate resume can start another turn.
                pause(room, task, "Turno OpenCode interrumpido antes de publicar. Revisa y reanuda la tarea.", pclient)
                interrupted = run["run_id"]
        if not interrupted and not task.get("opencode_handoff"):
            return None
    pclient = pclient or engine._paperclip_client(room)
    if interrupted:
        _cancel_remote(room, task, interrupted, pclient)
        return {"status": "paused", "run_id": interrupted, "task": task}
    _notify(room, task, pclient)
    return {"status": "uncertain" if task.get("opencode_handoff") else task["state"], "task": task}


def stop_local_workers(room, timeout=None):
    """Close the store to new pilot reservations and wait for any active worker before SQLite shutdown."""
    lock = engine._repo_lock(room.d["common"])
    with lock:
        room.store._closing_opencode = True
        remote_call = getattr(room, "_remote_call", None)
        if remote_call and (engine._pc(room).get("active_task") or {}).get("active_run"):
            engine.pause_task(room, reason="Dot Chat está cerrando la sala.")
        worker = _workers.get(room.d["common"])
        if worker and worker.room.store is room.store:
            owner = worker.room
            task = engine._pc(owner).get("active_task")
            if task and (task.get("active_run") or {}).get("run_id") == worker.run_id:
                pause(owner, task, "Dot Chat está cerrando la sala.", None)
        else:
            worker = None
    if remote_call and not remote_call.wait(timeout):
        return False
    return worker is None or worker.done.wait(timeout)
