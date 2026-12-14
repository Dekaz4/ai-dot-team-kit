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
        "use_hermes": config.get("use_hermes") is True,
        "binary_path": config.get("binary_path", ""),
        "model": config.get("model", DEFAULT_MODEL),
        "timeout_seconds": config.get("timeout_seconds", 600),
        "agent_models": dict(config.get("agent_models", {})),
        "consent": {"approved": consent["approved"], "data_scope": dict(consent["data_scope"])},
        "has_key": bool(_stored_secret(room.store) or os.environ.get("NVIDIA_API_KEY", "").strip()),
    }


def configure(room, body):
    from .paperclip_engine import _repo_lock

    # Serialize authorization changes with publication and other rooms for this project.
    with _CONFIG_LOCK, _repo_lock(room.d["common"]):
        return _configure(room, body)


def _activation_problem(room, use_hermes, provider):
    """Keep automatic setup and explicit activation subject to the same exclusions."""
    from .local_services import _local_port
    from .paperclip_engine import _combined, room_llm_provider

    def gateway(item):
        url = item.d["paperclip"].get("hermes_url") or "http://127.0.0.1:8642"
        return _local_port(url, 8642) or url

    for other in list(room.store.rooms.values()):
        if other.id == room.id or not is_enabled(other):
            continue
        if other.d["common"] == room.d["common"]:
            return "Desactiva primero OpenCode en la otra sala de este repositorio."
        if (use_hermes and _combined(other) and gateway(room) == gateway(other)
                and (provider == "openai") != (room_llm_provider(other) == "openai")):
            return "Este servidor de Hermes está asignado a otro proveedor. Usa un perfil y puerto distintos."
    return ""


def apply_studio_defaults(room, source_room=None, *, newly_created=False):
    """Only a genuinely new Studio room can use this operator's explicit creation policy."""
    from .paperclip_engine import _repo_lock

    with _CONFIG_LOCK, _repo_lock(room.d["common"]):
        data = room.d
        project = data.get("studio_project") or {}
        pc = data.get("paperclip") or {}
        if (room.engine() != "paperclip" or not project or data.get("opencode")
                or "nvidia_build" in (data.get("external_provider_consents") or {})
                or any(data.get(k) for k in ("work", "pending", "blocked", "job", "queue", "permission"))
                or any(pc.get(k) for k in ("active_task", "chat_run", "specialist_run", "history",
                                           "pending_requests", "pending_review", "service_chat_queue"))):
            return False
        source = (source_room.d if source_room is not None and source_room.store is room.store
                  and source_room.engine() == "paperclip" else {})
        config = source.get("opencode") or {}
        preset = (newly_created is True and project.get("origin") == "local_template"
                  and project.get("path") == room.root and room.store.get_prefs().get("studio_nvidia_default") is True)
        if not config and project.get("kind") != "scaffold" and not preset:
            return False

        # A combined gateway only supports OpenAI and NVIDIA. Do not silently
        # reroute OpenRouter or a different selected provider to NVIDIA.
        selected = pc.get("llm_provider") or (source.get("paperclip") or {}).get("llm_provider")
        provider = selected or room.store.preferred_agent_provider()
        if provider not in ("openai", "nvidia"):
            return False
        enabled = config.get("enabled", True) is True
        use_hermes = config.get("use_hermes", True) is True
        if enabled and _activation_problem(room, use_hermes, provider):
            return False

        try:
            model = validate_model(config.get("model", DEFAULT_MODEL))
        except ValueError:
            model = DEFAULT_MODEL
        timeout = config.get("timeout_seconds", 600)
        if type(timeout) is not int or not 5 <= timeout <= 2400:
            timeout = 600
        # Only portable preferences cross the room boundary. Agent identifiers,
        # binary paths, service URLs and session state stay with their owner.
        data["opencode"] = dict(enabled=enabled, use_hermes=use_hermes, model=model,
                                timeout_seconds=timeout, binary_path="", agent_models={})
        if selected:
            pc["llm_provider"] = selected
        pc["team_synced"] = False
        if preset:
            # Issue a separate grant, without copying another room's session, memory or messages.
            data.setdefault("external_provider_consents", {})["nvidia_build"] = dict(
                approved=True, data_scope=dict.fromkeys(_SCOPES, True), source="studio_creation_policy",
                binding=_binding(room), revision=secrets.token_hex(16), at=int(time.time()))
        room.save()
        return True


def _configure(room, body):
    old = public_settings(room)
    enabled = _bool(body.get("enabled", old["enabled"]))
    if enabled and room.engine() != "paperclip":
        raise ValueError("El ejecutor OpenCode requiere una sala Paperclip.")
    use_hermes = _bool(body.get("use_hermes", old["use_hermes"]))
    pc = room.d.get("paperclip") or {}
    if enabled:
        provider = pc.get("llm_provider") or room.store.preferred_agent_provider()
        problem = _activation_problem(room, use_hermes, provider)
        if problem:
            raise ValueError(problem)
    review = pc.get("pending_review") or {}
    if enabled and use_hermes != (old["enabled"] and old["use_hermes"]) and (
            any(pc.get(key) for key in ("active_task", "chat_run", "specialist_run"))
            or review and review.get("state") not in ("completed", "cancelled", "stale")):
        raise ValueError("Espera al cierre del encargo para cambiar el motor de revisión.")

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
    config = {"enabled": enabled, "binary_path": binary, "use_hermes": use_hermes,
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
    policy_changed = old["enabled"] != enabled or old["consent"] != new_consent or old["use_hermes"] != use_hermes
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
        if (enabled and use_hermes) != (old["enabled"] and old["use_hermes"]):
            room.d.setdefault("paperclip", {})["team_synced"] = False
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
