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
        db.execute(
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


def _identity(store, room_id, actor):
    """Names are display labels. Resolve them only against the current room."""
    room = getattr(store, "rooms", {}).get(room_id)
    members = getattr(store, "members", {})
    pc = (room.d.get("paperclip") or {}) if room else {}
    entries = [p for group in ("agent_map", "specialist_profiles") for p in (pc.get(group) or {}).values()]
    if isinstance(actor, dict):
        if actor.get("member_id"):
            return "member:" + actor["member_id"]
        if actor.get("agent_id"):
            for entry in entries:
                if entry.get("agent_id") == actor["agent_id"] and entry.get("member_id"):
                    return "member:" + entry["member_id"]
            return "paperclip:" + actor["agent_id"]
        actor = actor.get("name")
    check(isinstance(actor, str) and actor.strip(), "Identificador de agente requerido para memoria privada")
    label = actor.strip().casefold()
    if room:
        for mid in room.d.get("members", ()):
            card = members.get(mid, {})
            if label == card.get("name", "").casefold():
                return "member:" + mid
        # A stale Paperclip label must never alias a renamed or detached local member.
        if actor in room.d.get("members", ()):
            return "member:" + actor
        for entry in entries:
            if (not entry.get("member_id") and entry.get("agent_id")
                    and label == entry.get("name", "").casefold()):
                return "paperclip:" + entry["agent_id"]
    # Logical identities, e.g. MASTER IA and specialist:<skill>, are room-local too.
    # Never adopt an unassigned alias when a new member later takes its name.
    return "alias:" + label


def migrate_agent_keys(store):
    """Adopt legacy display-name rows once, before agents can be renamed."""
    ensure_tables(store.db)
    with store.db:
        for room_id, old in store.db.execute(
                "SELECT room,agent FROM memories WHERE scope='agent'").fetchall():
            if old.startswith(("member:", "paperclip:", "alias:", "unresolved:")):
                continue
            new = _identity(store, room_id, old)
            if store.db.execute(
                    "SELECT 1 FROM memories WHERE room=? AND scope='agent' AND agent=?",
                    (room_id, new)).fetchone():
                # Never overwrite canonical history or retry a stale name after it changes hands.
                new = "unresolved:" + old
            store.db.execute("UPDATE memories SET agent=? WHERE room=? AND scope='agent' AND agent=?",
                             (new, room_id, old))


def rebind_member(store, room_id, old_mid, new_mid):
    """Copy-on-write detaches a card from another room, preserving this room's notes."""
    ensure_tables(store.db)
    with store.db:
        store.db.execute(
            "UPDATE memories SET agent=? WHERE room=? AND scope='agent' AND agent=?",
            ("member:" + new_mid, room_id, "member:" + old_mid))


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
    akey = _identity(store, room_id, agent_key)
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
    akey = _identity(store, room_id, agent_key)
    items = _load_list(store.db, room_id, akey, "agent")
    return items[-limit:]


def provider_scope_allows(room, scope):
    """Apply the same room and repository consent to Hermes context as to OpenCode."""
    from . import opencode_settings, paperclip_engine

    if (room and (room.d.get("studio_project") or paperclip_engine._combined(room))
            and paperclip_engine.room_llm_provider(room) == "nvidia"):
        consent = opencode_settings.public_settings(room)["consent"]
        return consent.get("approved") is True and consent.get("data_scope", {}).get(scope) is True
    return True


def build_context_bundle(store, room_id, agent_key, *, room_limit=12, agent_limit=12):
    """Return strictly scoped context for (room_id, agent_key), preserving local notes on revocation."""
    room = getattr(store, "rooms", {}).get(room_id)
    if not provider_scope_allows(room, "memory"):
        return {"room_memory": [], "private_agent_memory": []}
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
