"""Keep a local project order until this room can start its first milestone."""
import json
from threading import RLock

from . import automation, opencode_settings, studio_handoff

# Only protects local reservation and control transitions. Never wait here for a provider.
_lock = RLock()
_WAITING = ("needs_setup", "needs_consent")
_BUSY = ("queued", "planning")


def _project(room):
    if not room or (room.d.get("studio_project") or {}).get("kind") != "scaffold":
        return None
    return room.d["studio_project"] if room.engine() == "paperclip" else None


def _record(room):
    return (room.d.get("paperclip") or {}).get("studio_launch") or {}


def _requirement(room):
    config = opencode_settings.public_settings(room)
    if not automation.delegated(room):
        return "needs_setup", "preferences", "Activa la delegación y el trabajo automático para iniciar el primer hito."
    if not (config["enabled"] and config["use_hermes"]):
        return "needs_setup", "configure", "Revisa la conexión de esta sala. El primer hito necesita OpenCode y Hermes."
    if not config["has_key"]:
        return "needs_setup", "configure", "Configura la clave de NVIDIA Build para que OpenCode pueda implementar el hito."
    grant = config["consent"]
    if not (grant["approved"] and grant["data_scope"].get("code") and opencode_settings.session_scope(room)):
        return ("needs_consent", "authorize", "Falta tu permiso para enviar el objetivo y el código de esta sala "
                "a NVIDIA Build. El historial y la memoria son opcionales.")
    return None


def projection(room):
    if not _project(room):
        return {}
    pc = room.d["paperclip"]
    order = _record(room)
    state = order.get("state", "idle")
    base = studio_handoff.product_base(room)
    if pc.get("active_task") or state == "submitted" or not base:
        return {}
    detail = order.get("detail", "")
    action = ""
    if room.d.get("blocked") or state == "paused":
        state, detail = "paused", "La preparación del primer hito está en pausa."
    elif state in _WAITING:
        state, action, detail = _requirement(room) or ("idle", "start", "El equipo ya puede preparar el primer hito.")
    elif state in ("idle", "cancelled", "blocked"):
        if state == "idle" and not studio_handoff.can_start(room):
            return {}
        action = "retry" if state == "blocked" else "start"
        if base != _project(room)["sha"] and order.get("sha") != base:
            if not studio_handoff.can_start(room):
                return {}
            detail = "La documentación ya está integrada. Falta crear y probar la primera versión de la aplicación."
        detail = detail or "Prepara el primer hito aquí con el equipo de esta sala."
    return dict(state=state, detail=detail, action=action, requested=state in (*_BUSY, *_WAITING, "paused"))


def pending(room):
    return _record(room).get("state") in (*_WAITING, *_BUSY, "paused", "blocked")


def _set(room, order, state, detail, *, announce=False):
    order.update(state=state, detail=detail)
    room.save()
    if announce:
        room.event("Dekaz", detail, coordination=True, reply=order["message_id"],
                   key=f"studio-launch-{room.id}-{order['message_id']}-{order['epoch']}-{state}",
                   evidence={"kind": "studio_launch", "state": state})


def _reserve(room, order):
    """Return one immutable ticket, even if a save and the order arrive together."""
    pc = room.d["paperclip"]
    if room.d.get("blocked") or pc.get("active_task"):
        return None
    missing = _requirement(room)
    if missing:
        state, _, detail = missing
        _set(room, order, state, detail, announce=order.get("detail") != detail)
        return None
    if not studio_handoff.can_start(room):
        _set(room, order, "blocked", "Ya hay trabajo o una decisión pendiente. Revisa el estado de la sala.", announce=True)
        return None
    order["scope"] = opencode_settings.session_scope(room)
    _set(room, order, "queued", "Primer hito en cola. Voy a comprobar los servicios de esta sala.")
    return (order["message_id"], order["epoch"], order["scope"])


def request(room, message_id, origin_channel="master", *, interpret=False, retry=False):
    """Register only an explicit order, never an app startup or a room selection."""
    project = _project(room)
    if not project or not message_id:
        return None
    with _lock:
        pc = room.d["paperclip"]
        old = _record(room)
        if (message_id <= old.get("seen", 0) or room.d.get("blocked") or pc.get("active_task")
                or (pc.get("studio_handoff") or {}).get("state") == "submitted"):
            return None
        if old.get("state") in (*_BUSY, "paused", "submitted"):
            old["seen"] = message_id
            room.save()
            return None
        chain = pc.get("auto_chain") or {}
        if old.get("state") == "cancelled" and not chain.get("finishing") and not chain.get("release"):
            chain["paused"] = False
        if not studio_handoff.can_start(room):
            return None
        opencode_settings.apply_studio_defaults(room)
        if old.get("state") in _WAITING and not interpret:
            old["seen"] = message_id
            return _reserve(room, old)
        order = dict(message_id=message_id, seen=message_id, origin_channel=origin_channel,
                     epoch=pc.get("control_epoch", 0), sha=studio_handoff.product_base(room), interpret=interpret)
        if retry and old.get("state") == "blocked" and old.get("interpret") and old.get("sha") == order["sha"]:
            order.update(interpret=True, instruction_id=old.get("instruction_id", old["message_id"]),
                         origin_channel=old["origin_channel"], interpreted=old.get("interpreted"))
        pc["studio_launch"] = order
        return _reserve(room, order)


def after_settings(room, *, start=False):
    """A settings save cannot revive cancelled, paused, failed or completed work."""
    with _lock:
        if not _project(room):
            return None
        order = _record(room)
        if order.get("state") in _WAITING:
            return _reserve(room, order)
        if start and not order and not _requirement(room) and studio_handoff.can_start(room):
            message = room.event("Sistema", "Se ha solicitado el primer hito desde Conexiones.",
                                 key=f"studio-start-settings-{room.id}")
            return request(room, message)
        return None


def control(room, action):
    with _lock:
        order = _record(room)
        if not pending(room):
            return None
        if action == "stop" and order["state"] != "paused":
            order["previous"] = order["state"]
            _set(room, order, "paused", "Preparación del primer hito en pausa.")
        elif action == "cancel":
            _set(room, order, "cancelled", "Primer hito cancelado. Se conserva el proyecto.")
        elif action == "resume" and order["state"] == "paused":
            if order.pop("previous", None) == "blocked":
                _set(room, order, "blocked", "Revisa el último aviso antes de reintentar el primer hito.")
                return None
            order["epoch"] = room.d["paperclip"].get("control_epoch", 0)
            return _reserve(room, order)
        return None


def recover(room):
    """Never replay an uncertain remote request when restarting the desktop."""
    with _lock:
        pc = room.d.get("paperclip") or {}
        for wait in list((pc.get("service_waits") or {}).values()):
            if str(wait.get("turn", "")).startswith("studio:"):
                room.service_notice(wait["turn"], wait["service"], "superseded", "")
        order = _record(room)
        if order.get("state") not in _BUSY:
            return
        if pc.get("active_task") or (pc.get("studio_handoff") or {}).get("state") == "submitted":
            _set(room, order, "submitted", "Paperclip ya registró el primer hito.")
        else:
            _set(room, order, "blocked", "La preparación se interrumpió. Comprueba el estado antes de reintentar.", announce=True)


def _matches(order, ticket):
    return ticket and (order.get("message_id"), order.get("epoch"), order.get("scope")) == ticket


def current(room, ticket):
    order = _record(room)
    return bool(_matches(order, ticket) and order["state"] in _BUSY
                and not room.d.get("blocked") and not room.d["paperclip"].get("active_task")
                and room.d["paperclip"].get("control_epoch", 0) == ticket[1]
                and opencode_settings.session_scope(room) == ticket[2]
                and _project(room) and order["sha"] and studio_handoff.product_base(room) == order["sha"]
                and not _requirement(room))


def run(room, ticket, *, on_progress=None, ready=None):
    """Serial room worker. Recheck authorization after waiting and before the handoff."""
    with _lock:
        order = _record(room)
        if not _matches(order, ticket) or order.get("state") != "queued":
            return
        _set(room, order, "planning", "Preparando el primer hito con el equipo de esta sala.")
    try:
        if not current(room, ticket) or (ready and not ready()) or not current(room, ticket):
            with _lock:
                if _matches(order, ticket) and order["state"] == "planning":
                    _set(room, order, "blocked", "Revisa los permisos y los servicios antes de reintentar el primer hito.",
                         announce=True)
            return
        request_id = f"launch-{ticket[0]}-{ticket[1]}"
        instruction = ""
        if order.get("interpret"):
            from . import studio_instructions
            instruction_id = order.get("instruction_id", ticket[0])
            row = room.db.execute("SELECT body FROM events WHERE room=? AND id=?", (room.id, instruction_id)).fetchone()
            instruction = json.loads(row[0])["text"]
            if order.get("interpreted") == [order["sha"], ticket[2]]:
                answer = {"action": "build"}
            else:
                answer = studio_instructions.respond(
                    room, text=instruction, message_id=instruction_id, request_id=request_id, first=True,
                    origin_channel=order["origin_channel"], on_progress=on_progress)
            if answer.get("action") != "build" or not current(room, ticket):
                with _lock:
                    if _matches(order, ticket) and order["state"] == "planning":
                        _set(room, order, "idle", "Puedes continuar la conversación con el equipo en esta sala.")
                return answer
            order["interpreted"] = [order["sha"], ticket[2]]
            room.save()
        result = studio_handoff.start(
            room, message_id=ticket[0], request_id=request_id, instruction=instruction,
            origin_channel=order["origin_channel"], on_progress=on_progress)
        with _lock:
            if _matches(order, ticket) and order["state"] == "planning":
                state = "submitted" if result["action"] == "submitted" else "blocked"
                _set(room, order, state, result["text"])
        return result
    except Exception:
        with _lock:
            if _matches(order, ticket) and order["state"] == "planning":
                _set(room, order, "blocked", "No pude confirmar el primer hito. Revisa la conexión y el estado de Paperclip.",
                     announce=True)
    finally:
        if on_progress:
            on_progress()
