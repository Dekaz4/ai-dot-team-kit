"""Persistent, strictly isolated room memory and per-agent private memory."""
import json
import threading
import time
import weakref

from .store import check, safe

MAX_MEMORY_ITEMS = 80
MAX_ITEM_CHARS = 800
_INIT_LOCK = threading.Lock()
_INITIALIZED_DBS = weakref.WeakSet()


def ensure_tables(db):
    if db in _INITIALIZED_DBS:
        return
    with _INIT_LOCK:
        if db in _INITIALIZED_DBS:
            return
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS memories(
                room TEXT NOT NULL,
                agent TEXT NOT NULL,
                scope TEXT NOT NULL,
                data TEXT NOT NULL,
                updated INTEGER NOT NULL,
                PRIMARY KEY(room, agent, scope)
            );
            """
        )
        try:
            _INITIALIZED_DBS.add(db)
        except TypeError:
            pass


def _load_list(db, room_id, agent_key, scope):
    ensure_tables(db)
    row = db.execute(
        "SELECT data FROM memories WHERE room=? AND agent=? AND scope=?",
        (room_id, agent_key, scope),
    ).fetchone()
    if not row:
        return []
    try:
        items = json.loads(row[0])
        return items if isinstance(items, list) else []
    except Exception:
        return []


def _save_list(db, room_id, agent_key, scope, items):
    ensure_tables(db)
    now = int(time.time())
    trimmed = items[-MAX_MEMORY_ITEMS:]
    with db:
        db.execute(
            "INSERT INTO memories(room, agent, scope, data, updated) VALUES(?,?,?,?,?) "
            "ON CONFLICT(room, agent, scope) DO UPDATE SET data=excluded.data, updated=excluded.updated",
            (room_id, agent_key, scope, json.dumps(trimmed, ensure_ascii=False), now),
        )
    return trimmed


def remember_room(store, room_id, text, *, author="Sistema", kind="decision", ref=""):
    """Store a shared decision/fact in this room's context (never shared with other rooms)."""
    clean = safe(" ".join(str(text or "").split()), max_len=MAX_ITEM_CHARS)
    items = _load_list(store.db, room_id, "__room__", "room")
    if items and items[-1].get("text") == clean and items[-1].get("kind") == kind:
        return items[-1]
    entry = {
        "text": clean,
        "author": str(author or "Sistema")[:64],
        "kind": str(kind or "decision")[:32],
        "ref": str(ref or "")[:128],
        "at": int(time.time()),
    }
    items.append(entry)
    _save_list(store.db, room_id, "__room__", "room", items)
    return entry


def get_room_memory(store, room_id, *, limit=20):
    items = _load_list(store.db, room_id, "__room__", "room")
    return items[-limit:]


def remember_agent(store, room_id, agent_key, text, *, kind="note", ref=""):
    """Store a private note for one specific agent inside one specific room."""
    check(isinstance(agent_key, str) and agent_key.strip(), "Identificador de agente requerido para memoria privada")
    akey = agent_key.strip().casefold()
    clean = safe(" ".join(str(text or "").split()), max_len=MAX_ITEM_CHARS)
    items = _load_list(store.db, room_id, akey, "agent")
    if items and items[-1].get("text") == clean and items[-1].get("kind") == kind:
        return items[-1]
    entry = {
        "text": clean,
        "kind": str(kind or "note")[:32],
        "ref": str(ref or "")[:128],
        "at": int(time.time()),
    }
    items.append(entry)
    _save_list(store.db, room_id, akey, "agent", items)
    return entry


def get_agent_memory(store, room_id, agent_key, *, limit=20):
    if not agent_key:
        return []
    akey = str(agent_key).strip().casefold()
    items = _load_list(store.db, room_id, akey, "agent")
    return items[-limit:]


def build_context_bundle(store, room_id, agent_key, *, room_limit=12, agent_limit=12):
    """Return strictly scoped context for (room_id, agent_key): shared room memory + this agent's private notes only."""
    return {
        "room_memory": get_room_memory(store, room_id, limit=room_limit),
        "private_agent_memory": get_agent_memory(store, room_id, agent_key, limit=agent_limit),
    }


def summary_for_room(store, room_id):
    ensure_tables(store.db)
    room_items = get_room_memory(store, room_id, limit=50)
    rows = store.db.execute(
        "SELECT agent, data FROM memories WHERE room=? AND scope='agent'",
        (room_id,),
    ).fetchall()
    by_agent = {}
    for ag, raw in rows:
        try:
            arr = json.loads(raw)
            by_agent[ag] = len(arr) if isinstance(arr, list) else 0
        except Exception:
            by_agent[ag] = 0
    return {
        "room_notes": len(room_items),
        "agent_notes": by_agent,
    }
