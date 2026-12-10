"""Local opt-in, credentials and scoped continuation for the Paperclip execute pilot."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time

from .private import protect_text, unprotect_text


DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
_CREDENTIAL = "cred:nvidia_build:DEFAULT"
_SCOPES = ("code", "messages", "memory")
_CONFIG_LOCK = threading.Lock()


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _binding(room):
    return _digest([room.id, room.d["common"], "nvidia_build"])


def _consent(room):
    data = room.d.get("external_provider_consents", {}).get("nvidia_build", {})
    if not data.get("revision") or data.get("binding") != _binding(room):
        return {"approved": False, "data_scope": dict.fromkeys(_SCOPES, False)}
    return data


def session_scope(room):
    """Rotates on revocation, narrower permissions or disabling the pilot."""
    return _consent(room).get("revision", "")


def is_enabled(room):
    return room.engine() == "paperclip" and room.d.get("opencode", {}).get("enabled") is True


def _stored_secret(store):
    row = store.db.execute("SELECT value FROM settings WHERE key=?", (_CREDENTIAL,)).fetchone()
    return row[0] if row and row[0].startswith("win:") else ""


def nvidia_key(store):
    stored = _stored_secret(store)
    if stored:
        return unprotect_text(stored)
    return os.environ.get("NVIDIA_API_KEY", "").strip()


def validate_binary_path(value):
    if value == "":
        return value
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        raise ValueError("Ruta de OpenCode no válida.")
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("Indica la ruta absoluta del ejecutable de OpenCode.")
    names = {"opencode.exe", "opencode.cmd"} if os.name == "nt" else {"opencode"}
    if path.name.lower() not in names or not path.is_file():
        raise ValueError("Selecciona el ejecutable instalado de OpenCode.")
    return str(path)


def validate_model(value):
    part = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
    if not isinstance(value, str) or len(value) > 160 or not re.fullmatch(part + "/" + part, value):
        raise ValueError("Indica un modelo del catálogo de NVIDIA Build con formato organización/modelo.")
    return value


def _bool(value):
    if type(value) is not bool:
        raise ValueError("Los permisos de OpenCode deben ser booleanos.")
    return value


def public_settings(room):
    config = room.d.get("opencode", {})
    consent = _consent(room)
    return {
        "enabled": is_enabled(room),
        "binary_path": config.get("binary_path", ""),
        "model": config.get("model", DEFAULT_MODEL),
        "timeout_seconds": config.get("timeout_seconds", 600),
        "agent_models": dict(config.get("agent_models", {})),
        "consent": {"approved": consent["approved"], "data_scope": dict(consent["data_scope"])},
        "has_key": bool(_stored_secret(room.store) or os.environ.get("NVIDIA_API_KEY", "").strip()),
    }


def configure(room, body):
    from .paperclip_engine import _repo_lock

    # Share the publication lock so consent changes and the final Git CAS have an order.
    # Serializing configuration across rooms keeps the pilot opt-in unique in this studio.
    with _CONFIG_LOCK, _repo_lock(room.d["common"]):
        return _configure(room, body)


def _configure(room, body):
    old = public_settings(room)
    enabled = _bool(body.get("enabled", old["enabled"]))
    if enabled and room.engine() != "paperclip":
        raise ValueError("El ejecutor OpenCode requiere una sala Paperclip.")
    if enabled and any(is_enabled(other) for other in room.store.rooms.values() if other.id != room.id):
        raise ValueError("Desactiva primero el piloto OpenCode en la otra sala.")

    overrides = body.get("agent_models", old["agent_models"])
    if not isinstance(overrides, dict) or len(overrides) > 100:
        raise ValueError("Mapa de modelos por agente no válido.")
    for agent_id, model in overrides.items():
        if not isinstance(agent_id, str) or not re.fullmatch(r"[\w.-]{1,128}", agent_id):
            raise ValueError("Identificador de agente no válido.")
        validate_model(model)
    timeout = body.get("timeout_seconds", old["timeout_seconds"])
    if type(timeout) is not int or not 5 <= timeout <= 2400:
        raise ValueError("El tiempo máximo debe estar entre 5 y 2400 segundos.")
    binary = body.get("binary_path", old["binary_path"])
    if binary != old["binary_path"]:
        binary = validate_binary_path(binary)
    config = {"enabled": enabled, "binary_path": binary,
              "model": validate_model(body.get("model", old["model"])), "timeout_seconds": timeout,
              "agent_models": dict(overrides)}
    asked = body.get("consent", old["consent"])
    if not isinstance(asked, dict) or not isinstance(asked.get("data_scope"), dict):
        raise ValueError("Falta el alcance de datos para NVIDIA Build.")
    scope = {k: _bool(asked["data_scope"].get(k, False)) for k in _SCOPES}
    new_consent = {"approved": _bool(asked.get("approved", False)), "data_scope": scope}
    if new_consent["approved"] and not scope["code"]:
        raise ValueError("Para ejecutar sobre archivos, autoriza el código del proyecto.")
    consent = _consent(room)
    policy_changed = old["enabled"] != enabled or old["consent"] != new_consent
    if policy_changed or not consent.get("revision"):
        consent = dict(new_consent, binding=_binding(room), at=int(time.time()), revision=secrets.token_hex(16))
    api_key = body.get("api_key", "")
    if not isinstance(api_key, str) or len(api_key) > 4096 or any(char.isspace() for char in api_key):
        raise ValueError("Clave de NVIDIA Build no válida.")
    clear = _bool(body.get("clear_key", False))
    if api_key and clear:
        raise ValueError("Elige guardar o borrar la clave de NVIDIA Build.")
    if api_key and os.name != "nt":
        raise ValueError("En este sistema, establece NVIDIA_API_KEY en el entorno de Dot Chat.")
    protected = protect_text(api_key) if api_key else None
    task = (room.d.get("paperclip") or {}).get("active_task") or {}
    if policy_changed and (task.get("active_run") or {}).get("executor") == "opencode":
        from .opencode_pilot import pause
        # Stop any queued retry before returning a successful change of consent.
        pause(room, task, "La autorización de OpenCode ha cambiado.", pclient=None)
    with room.db:
        if protected:
            room.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (_CREDENTIAL, protected))
        elif clear:
            room.db.execute("DELETE FROM settings WHERE key=?", (_CREDENTIAL,))
        room.d["opencode"] = config
        room.d.setdefault("external_provider_consents", {})["nvidia_build"] = consent
        room._save()
    return public_settings(room)


def execution_settings(room, agent_id):
    config = public_settings(room)
    consent = config["consent"]
    if not config["enabled"] or not consent["approved"] or not consent["data_scope"]["code"]:
        raise ValueError("Autoriza NVIDIA Build y el envío de código en esta sala antes de ejecutar.")
    key = nvidia_key(room.store)
    if not key:
        raise ValueError("Configura la clave de NVIDIA Build para el ejecutor OpenCode.")
    return {"binary_path": config["binary_path"], "model": config["agent_models"].get(agent_id, config["model"]),
            "timeout_seconds": config["timeout_seconds"], "data_scope": consent["data_scope"],
            "session_scope": session_scope(room), "api_key": key}


def _context(room, task, agent_id, model, head_sha):
    return _digest([_binding(room), session_scope(room), task["issue_id"], agent_id, model, head_sha,
                    sorted(task.get("allowed_paths", []))])


def resume_session(room, task, agent_id, model):
    state = task.get("opencode_session") or {}
    if is_enabled(room) and _consent(room)["approved"] and state.get("context") == _context(
            room, task, agent_id, model, task["head_sha"]):
        return state.get("session_id")
    return None


def remember_session(room, task, agent_id, model, session_id, head_sha):
    """Caller owns the task lock and persists this with the delivery receipt."""
    if not isinstance(session_id, str) or not re.fullmatch(r"ses_[A-Za-z0-9_-]{1,128}", session_id):
        task.pop("opencode_session", None)
        return
    task["opencode_session"] = {"session_id": session_id, "context": _context(room, task, agent_id, model, head_sha)}
