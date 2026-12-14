"""Recover a single, final /v1/chat/completions reply from local Studio Hermes.

The gateway creates its own API session id. Pin the exact outgoing JSON and
an opaque, per-dispatch marker before sending. Never guess from a timestamp,
project name, or the latest conversation. Only the caller may publish a reply.
"""

import hashlib
import json
import math
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path


_LOCAL_GATEWAYS = ("http://127.0.0.1:8642", "http://localhost:8642")
_MARKER = "_dotchat_receipt"
_WINDOW = 600  # Same horizon as dialogue_runner.reconcile_chat_run.


def _fingerprint(room, run, content):
    # Keep local paths, private identifiers and the original prompt out of the receipt.
    identity = [room.id, str(room.d["common"]), run["worker_url"], run["run_id"],
                run["dispatch_id"], run["started_at"], run["agent"], run.get("agent_id"),
                run.get("route_model"), run.get("revision"), run.get("reply"), content]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode("utf-8")).hexdigest()


def prepare(room, run, messages):
    """Return a fresh wire prompt and a small receipt to persist before dispatch."""
    if (str(run.get("worker_url", "")).rstrip("/") not in _LOCAL_GATEWAYS
            or not messages or not isinstance(messages[-1], dict) or messages[-1].get("role") != "user"):
        return messages, None
    try:
        payload = json.loads(messages[-1]["content"])
        if not isinstance(payload, dict) or _MARKER in payload:
            return messages, None
        marker = secrets.token_hex(16)
        payload[_MARKER] = marker
        content = json.dumps(payload, ensure_ascii=False)
        receipt = {"marker": marker, "sha256": _fingerprint(room, run, content)}
    except (KeyError, TypeError, ValueError, RecursionError):
        return messages, None
    return [*messages[:-1], {**messages[-1], "content": content}], receipt


def _lookup(db, room, run, receipt):
    start = float(run["started_at"])
    if not math.isfinite(start) or start <= 0:
        return None
    # Match the marker *before* checking completion. A second unfinished copy of
    # the same request is ambiguous too. Keep all reads in the same snapshot.
    candidates = db.execute("""
        SELECT s.id, s.started_at, s.model, s.input_tokens, s.output_tokens, s.cache_read_tokens,
               s.actual_cost_usd, s.api_call_count, s.tool_call_count, s.message_count
          FROM sessions s JOIN messages m ON m.session_id = s.id
         WHERE s.source = 'api_server' AND s.started_at BETWEEN ? AND ?
           AND m.role = 'user'
           AND CASE WHEN json_valid(m.content) THEN json_extract(m.content, ?) END = ?
         LIMIT 2
    """, (start, start + _WINDOW, "$." + _MARKER, receipt["marker"])).fetchall()
    if len(candidates) != 1:
        return None
    session = candidates[0]
    if (not session["id"].startswith("api-") or not isinstance(session["model"], str)
            or not session["model"].strip() or session["api_call_count"] != 1
            or session["tool_call_count"] != 0 or session["message_count"] != 3):
        return None
    rows = db.execute("""
        SELECT role, content, timestamp, finish_reason, display_kind, tool_calls, active, compacted
          FROM messages WHERE session_id = ? ORDER BY id LIMIT 4
    """, (session["id"],)).fetchall()
    if [m["role"] for m in rows] != ["user", "assistant", "session_meta"]:
        return None
    user, answer, final = rows
    if not (session["started_at"] <= user["timestamp"] <= answer["timestamp"]
            <= final["timestamp"] <= start + _WINDOW):
        return None
    if any(m["active"] != 1 or m["compacted"] != 0 or m["tool_calls"] for m in rows):
        return None
    if _fingerprint(room, run, user["content"]) != receipt["sha256"]:
        return None
    text = answer["content"]
    if (answer["finish_reason"] != "stop" or answer["display_kind"]
            or not isinstance(text, str) or not text.strip()):
        return None
    usage = {"input_tokens": session["input_tokens"], "output_tokens": session["output_tokens"],
             "cached_tokens": session["cache_read_tokens"]}
    if any(v is not None and (not isinstance(v, int) or v < 0) for v in usage.values()):
        return None
    cost = session["actual_cost_usd"]
    if cost is not None:
        if not math.isfinite(cost) or cost < 0:
            return None
        usage["cost_usd"] = cost
    return {"run_id": run["dispatch_id"], "state": "completed", "finish_reason": "stop",
            "model": session["model"], "text": text, "usage": usage}


def recover(room, run):
    """Read only the managed profile. Missing, busy or unfamiliar caches are inconclusive."""
    receipt = run.get("hermes_receipt")
    if (not isinstance(receipt, dict) or not isinstance(receipt.get("marker"), str)
            or len(receipt["marker"]) != 32
            or str(run.get("worker_url", "")).rstrip("/") not in _LOCAL_GATEWAYS):
        return None
    try:
        home = Path(room.store.home).resolve()
        path = home / "services" / "studio-hermes" / "state.db"
        if not path.is_file() or path.resolve() != path:
            return None
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            return _lookup(db, room, run, receipt)
    except (sqlite3.Error, OSError, AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
