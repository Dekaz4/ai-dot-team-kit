"""Local command routing and projections shared by the desktop and MiDot."""
import re
import threading
from . import automation, dialogue_runner, master_orchestrator, opencode_settings, paperclip_engine
from . import studio_launch
from .store import check

_inbox_lock = threading.Lock()


def once(room, message_id, action, callback):
    """Keep control retries separate from work retries, including after a desktop restart."""
    key = f"studio:control:{room.id}:{message_id}:{action}"
    with _inbox_lock, room.db:
        previous = room.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if previous:
            if previous[0] == "done":
                return {"action": action, "duplicate": True}
            raise ValueError("Ya se recibió esa indicación. Consulta el estado antes de dar otra orden.")
        room.db.execute("INSERT INTO settings VALUES (?, 'started')", (key,))
    try:
        result = callback()
    except Exception:
        with _inbox_lock, room.db:
            room.db.execute("DELETE FROM settings WHERE key=?", (key,))
        raise
    with _inbox_lock, room.db:
        room.db.execute("UPDATE settings SET value='done' WHERE key=?", (key,))
    return result


def next_milestone(room, text):
    if (room.d.get("studio_project") or {}).get("kind") != "scaffold":
        return False
    order = (room.d.get("paperclip") or {}).get("studio_launch") or {}
    if (order.get("state") in ("cancelled", "queued", "planning", "blocked", "needs_consent", "needs_setup")
            and not room.d["paperclip"].get("active_task")
            and " ".join(text.casefold().strip(" .!").split()) == "implementa el primer hito"):
        return True
    from . import studio_handoff
    return studio_handoff.eligible(room, text)


def command(text):
    if automation.is_progress_query(text):
        return "status"
    clean = re.sub(r"^@?(?:master[ _-]*ia|dekaz|equipo)[,:]?\s+", "",
                   " ".join(text.casefold().strip(" .!").split()))
    clean = clean.removeprefix("pues ").strip()
    for action, pattern in (
        ("stop", r"(?:pausa|pausar|para|det[eé]n)(?: (?:la tarea|la mejora|el trabajo|el equipo))?"),
        ("resume", r"(?:reanuda|reanudar|rean[uú]dalo)(?: (?:la tarea|la mejora|el trabajo))?"),
        ("cancel", r"(?:cancela|cancelar|canc[eé]lalo)(?: (?:la tarea|la mejora|el trabajo|el cierre|la revisi[oó]n))?"),
        ("finish", r"(?:finaliza|finalizar|cierra|cerrar) (?:la )?versi[oó]n"),
    ):
        if re.fullmatch(pattern, clean):
            return action
    return None


def status(room, text, message_id, origin_channel="master"):
    return paperclip_engine.orchestrate_from_chat(
        room, text=text, author="Dekaz" if origin_channel == "dekaz" else "MASTER",
        origin_channel=origin_channel, message_id=message_id)


def control(room, action, *, reason="", actor="MASTER", launch=None):
    """Controls never grant approval, restart an unrelated cycle, or change reviewer."""
    pc = room.d.setdefault("paperclip", {})
    chain = pc.setdefault("auto_chain", {})
    task = pc.get("active_task")
    review = dialogue_runner.pending_review(room)
    milestone = not task and studio_launch.pending(room)
    result = {}
    if action == "finish":
        return paperclip_engine.request_finish_release(room)
    if action == "stop":
        if task and task.get("state") in ("running", "ready", "retry_pending"):
            result = paperclip_engine.pause_task(room, reason=reason or f"Pausado por {actor}")
        result.setdefault("paused", True)
        if not chain.get("paused"):
            chain["resume_continuous"] = bool(chain.get("active") and not chain.get("finishing")
                                              and not task and not review)
        if chain.get("finishing") and not (chain.get("release") or {}).get("state") in ("draining", "final_polish"):
            chain["finishing"] = False
        chain.update(paused=True, active=False)
        pc["control_epoch"] = int(pc.get("control_epoch", 0)) + 1
        room.d["blocked"] = True
        detail = "Trabajo en pausa. Pulsa Reanudar para continuar o Cancelar para archivarlo."
    elif action == "resume":
        check(not task or task.get("state") != "review_stop",
              "Hay dos rechazos. Revisa el alcance o cancela la tarea antes de continuar.")
        if task and task.get("state") in ("paused", "blocked", "retry_pending"):
            result = paperclip_engine.resume_task(room)
            check(result.get("resumed") is not False, result.get("error") or "El encargo sigue detenido.")
        room.d["blocked"] = False
        if (not task and (not review or review.get("release_id") and review.get("state") in ("incomplete", "stale"))
                and master_orchestrator.release_status(room).get("state") == "incomplete"):
            return paperclip_engine.request_finish_release(room)
        chain.update(paused=False)
        if chain.get("finishing"):
            chain["active"] = True
        detail = ("Se ha solicitado reanudar el encargo." if task or review else
                  "Sala reanudada. No hay un encargo pendiente.")
        if chain.pop("resume_continuous", False) and not task and not review and not milestone and automation.delegated(room):
            chain["active"] = True
            result["resume_continuous"] = True
            detail = "Reanudo la búsqueda de mejoras que estaba en pausa."
    elif action == "cancel":
        handoff = pc.get("studio_handoff") or {}
        check(task or review or milestone or chain.get("finishing") or room.d.get("studio_draft")
              or handoff.get("state") == "planning" or
              pc.get("service_chat_queue") or (chain.get("release") or {}).get("state") in ("incomplete", "blocked"),
              "No hay una tarea, revisión ni borrador que cancelar.")
        result = paperclip_engine.cancel_task(room, reason=reason or f"Cancelada por {actor}") if task else {}
        if review:
            review["state"] = "cancelled"
        if handoff.get("state") == "planning":
            handoff["state"] = "cancelled"
        if pc.get("studio_submission"):
            pc["studio_cancelled_submission"] = pc.pop("studio_submission")
        if not task and not review:
            room.d.pop("studio_draft", None)
        chain.update(paused=True, active=False, finishing=False)
        chain.pop("resume_continuous", None)
        if chain.get("release") and chain["release"].get("state") != "done":
            chain["last_cancelled_release"] = chain.pop("release")
        for key in list(pc.get("service_chat_queue") or {}):
            pc["service_chat_queue"].pop(key, None)
        pc["control_epoch"] = int(pc.get("control_epoch", 0)) + 1
        room.d["blocked"] = False
        detail = "Encargo cancelado. Se conserva el historial y cualquier rama de trabajo."
    else:
        raise ValueError("Control de sala desconocido.")
    ticket = studio_launch.control(room, action) if milestone else None
    if milestone and action == "resume":
        detail = studio_launch.projection(room).get("detail") or "Sala reanudada."
    room.save()
    kind = {"stop": "auto_chain_paused", "resume": "auto_chain_resumed", "cancel": "studio_cancel"}[action]
    ev = paperclip_engine.orchestrator_announce(room, detail, evidence={"kind": kind})
    if action in ("stop", "cancel") and pc.get("studio_launch") and ev:
        pc["studio_launch"]["seen"] = max(pc["studio_launch"]["seen"], ev)
        room.save()
    if ticket and launch:
        launch(room, ticket)
    return {**result, "action": action, "detail": detail, "event_id": ev}


def projection(room, live=None):
    live = live or {}
    pc = room.d.get("paperclip") or {}
    task = pc.get("active_task") or {}
    run = task.get("active_run") or pc.get("chat_run") or pc.get("specialist_run") or {}
    release = master_orchestrator.release_status(room) if not task and pc else {}
    review = dialogue_runner.pending_review(room) if not task else None
    if release.get("state") == "done" and (review or run or live.get("active")):
        release = {}
    from . import studio_projects
    project = (studio_projects.public_manifest(room) if room.d.get("studio_project") else None) or {}
    phase = task.get("phase") or live.get("phase") or ("verify" if review or release else "")
    assigned = task.get({"verify": "reviewer", "execute": "implementer"}.get(phase)) or {}
    state = task.get("state") or release.get("state") or (review or {}).get("state") or project.get("status", "idle")
    actor = run.get("actor_name") or live.get("agent") or assigned.get("name") or (review or {}).get("agent") or ""
    if not actor and phase in ("define", "close"):
        actor = "MASTER IA"
    provider = run.get("executor") or run.get("provider") or live.get("provider")
    engine = {"opencode": "OpenCode", "hermes": "Hermes", "openai": "Hermes",
              "nvidia": "NVIDIA", "openrouter": "OpenRouter"}.get(provider, "")
    if provider == "nvidia" and run.get("nvidia_transport") == "hermes":
        engine = "Hermes · NVIDIA"
    if not engine and task and phase == "execute" and opencode_settings.is_enabled(room):
        engine = "OpenCode previsto"
    waiting = live.get("phase") == "waiting_service"
    if waiting:
        state = "waiting_service"
    if room.d.get("blocked"):
        state = "paused"
    launch = studio_launch.projection(room)
    if launch and not task and not review and not release and not waiting:
        state = launch["state"]
        if launch["requested"]:
            phase = "define"
    steps = {"paused": "Reanuda o cancela el trabajo.", "review_stop": "Revisa los rechazos o cancela la tarea.",
             "awaiting_master_approval": "Revisa la versión antes de aprobarla.",
             "awaiting_integration": "La revisión ha terminado. Comprueba el cambio antes de integrarlo.",
             "waiting_service": live.get("stage"), "retry_pending": "El equipo espera para reintentar.",
             "incomplete": "Pulsa Reanudar para retomar la revisión."}
    active = (live.get("active") or run.get("state") == "running" and
              (run.get("remote_run_id") or run.get("executor") == "opencode" or pc.get("chat_run")))
    return {"phase": phase, "state": state, "actor": actor, "engine": engine, "stage": live.get("stage", ""),
            "active": bool(active and state != "paused" and not waiting),
            "task_title": task.get("title") or ("Finalizar versión" if release and state != "done" else
                                                 "Revisar el proyecto" if review else ""),
            "objective": project.get("objective", ""),
            "next_step": steps.get(state) or task.get("last_error") or release.get("detail") or launch.get("detail")
            or (project.get("next_step") if not task else "") or "",
            "sha": task.get("head_sha") or task.get("base_sha") or release.get("revision") or project.get("sha", "")}
