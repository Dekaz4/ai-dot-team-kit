"""Single source of truth for ideation, prototype launching and automatic retry recovery."""
import time

from . import chat_dialogue, ideation, memory, teams
from .paperclip import PaperclipError
from .store import check


def reconcile_idea_board(room):
    """Clear stale prototype_issue/prototype_block pointers from cancelled or recovered Paperclip tasks."""
    from . import paperclip_engine as engine

    pc = engine._pc(room)
    board = pc.get("idea_board")
    if not isinstance(board, dict):
        return board or {}
    changed = False
    active = pc.get("active_task")
    active_id = (active or {}).get("issue_id")
    proto_id = board.get("prototype_issue")
    history = pc.get("history") or []
    if proto_id and proto_id != active_id:
        matched = next((h for h in reversed(history) if h.get("issue_id") == proto_id), None)
        if matched and matched.get("state") == "cancelled":
            board["cancelled_selection"] = board.get("selected")
            board.pop("prototype_issue", None)
            board.pop("prototype_block", None)
            board.pop("prototype_retry_pending", None)
            changed = True
    if board.get("prototype_block") and not board.get("prototype_retry_pending"):
        has_closed = any(h.get("state") == "closed" or h.get("integrated_sha") for h in history)
        pc_ok = bool((pc.get("last_health") or {}).get("paperclip", {}).get("ok"))
        if active or has_closed or pc_ok or proto_id:
            board.pop("prototype_block", None)
            changed = True
    if changed:
        room.save()
    return board


def room_phase(room):
    """Return the unified workflow phase for a Paperclip room."""
    from . import paperclip_engine as engine

    reconcile_idea_board(room)
    pc = engine._pc(room)
    task = pc.get("active_task")
    if task and task.get("state") == "awaiting_master_approval":
        return "awaiting_master_approval"
    if engine._active_repo_task(room)[1]:
        return "active_task"
    board = pc.get("idea_board") or {}
    if board.get("ideas"):
        selected = board.get("selected")
        if type(selected) is int and 1 <= selected <= len(board["ideas"]):
            if not board.get("prototype_issue"):
                return "prototype_retry_pending" if board.get("prototype_retry_pending") else "idea_selected_unstarted"
        elif not selected:
            return "idea_choosing"
    if (pc.get("last_proposal") or {}).get("path"):
        return "proposal_ready"
    files = engine._repo_tracked_files(room)
    if chat_dialogue.initial_readme(files) and not board.get("ideas"):
        return "discovery"
    return "code_iteration"


def _legacy_delegated_choice(room, board):
    """Recover an Astra selection from older sessions only if it answered explicit delegation on this board."""
    from . import paperclip_engine as engine
    import re

    events = room.events(45)
    delegated_ids = {
        e["id"]
        for e in events
        if e.get("human") and e["id"] > (board.get("event_id") or 0) and ideation.delegate_choice(e["text"])
    }
    for e in reversed(events):
        if e["author"] != engine.ORCHESTRATOR_NAME or e.get("reply") not in delegated_ids:
            continue
        lead = e["text"].split("\n", 1)[0]
        m = re.search(r"(?i)\b(?:opci[oó]n|idea)\s+([1-3])\b", lead)
        if m:
            number = int(m.group(1))
            if number <= len(board["ideas"]) and board["ideas"][number - 1]["name"].casefold() in lead.casefold():
                return number
    return None


def _is_recoverable_paperclip_error(exc):
    if isinstance(exc, PaperclipError):
        return exc.kind in ("connection", "timeout", "uncertain", "conflict")
    return not isinstance(exc, ValueError)


def record_prototype_failure(room, board, exc, *, reply_to=None, on_progress=None):
    """Persist blocker state and schedule automatic background retry for transient Paperclip disconnects."""
    from . import paperclip_engine as engine

    why = str(exc)[:220] if isinstance(exc, ValueError) else "Comprueba la conexión con Paperclip."
    board["prototype_block"] = why
    recoverable = _is_recoverable_paperclip_error(exc)
    count = int(board.get("prototype_retry_count") or 0)
    if recoverable and count < 5:
        count += 1
        delay = min(120, 15 * (2 ** (count - 1)))
        board["prototype_retry_pending"] = True
        board["prototype_retry_count"] = count
        board["prototype_retry_after"] = int(time.time()) + delay
        msg = (
            f"La elección queda guardada. No inicié el prototipo: {why} "
            f"Reintentaré automáticamente en cuanto Paperclip vuelva a responder (intento {count}/5)."
        )
    else:
        board["prototype_retry_pending"] = False
        msg = f"La elección queda guardada. No inicié el prototipo: {why}"
    room.save()
    event = engine.orchestrator_announce(
        room,
        msg,
        reply=reply_to,
        evidence={"kind": "prototype_blocked", "retry_pending": bool(board.get("prototype_retry_pending"))},
    )
    engine._notify(on_progress)
    return {"orchestrated": True, "action": "prototype_blocked", "event_id": event, "retry_pending": bool(board.get("prototype_retry_pending"))}


def start_idea_prototype(room, board, number, *, message_id, request_id=None, origin_channel="master",
                         on_progress=None, paperclip_client=None, hermes_client=None):
    """Create the Paperclip issue for the selected idea's standalone prototype.html."""
    from . import paperclip_engine as engine

    idea = board["ideas"][number - 1]
    sub = engine.submit_request(
        room,
        title=f"Prototipo navegable de {idea['name']}",
        path="prototype.html",
        extra_paths=["prototype.css", "prototype.js"],
        prototype=True,
        criteria=[
            f"Público: {idea['audience']} Problema: {idea['problem']}",
            f"Flujo principal: {idea['prototype']} Diferenciación: {idea['difference']}",
            "Un HTML local y acotado (hasta 160 líneas), con CSS y JavaScript inline o en prototype.css y prototype.js si aportan claridad. Usa datos de ejemplo sin cuentas ni llamadas de red.",
            f"Validación propuesta: {idea['validation']}",
        ],
        request_id=request_id,
        message_id=message_id,
        source_channel=origin_channel,
        paperclip_client=paperclip_client,
        hermes_client=hermes_client,
    )
    if not sub.get("duplicate"):
        board.pop("prototype_block", None)
        board.pop("prototype_retry_pending", None)
        board.pop("prototype_retry_count", None)
        board.pop("prototype_retry_after", None)
        board.update(selected=number, next_question="", prototype_issue=sub["task"]["issue_id"])
        engine._pc(room)["last_proposal"] = None
        room.save()
        engine.orchestrator_announce(
            room,
            f"Encargo el prototipo de **{idea['name']}** en `prototype.html`. "
            f"@{sub['task']['implementer']['name']} implementa el flujo y @{sub['task']['reviewer']['name']} revisa el commit.",
            reply=message_id,
            evidence={"kind": "prototype_started", "issue_id": sub["task"]["issue_id"]},
        )
    engine._notify(on_progress)
    return {"orchestrated": True, "action": "prototype_submitted", "result": sub}


def advance_idea_board(room, *, message_id, request_id=None, choose_only=False, on_progress=None,
                       paperclip_client=None, hermes_client=None):
    """Choose once with technical input (if undecided), then launch the prototype without re-looping."""
    from . import paperclip_engine as engine
    from .automation import delegated

    pc = engine._pc(room)
    board = reconcile_idea_board(room) or {}
    ideas = board.get("ideas") or []
    check(ideas, "Todavía no hay ideas que comparar en esta sala.")
    if "prototype.html" in engine._repo_tracked_files(room) and not engine._active_repo_task(room)[1]:
        return {"orchestrated": False, "already_built": True}
    if board.get("prototype_issue") or engine._active_repo_task(room)[1]:
        event = engine.orchestrator_announce(
            room,
            "Ya hay un encargo registrado. Conservo la elección y no abro otro turno en paralelo.",
            reply=message_id,
            evidence={"kind": "prototype_already_planned"},
        )
        engine._notify(on_progress)
        return {"orchestrated": True, "action": "prototype_already_planned", "event_id": event}

    pclient, hclient = engine.make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
    number = board.get("selected") or _legacy_delegated_choice(room, board)
    if type(number) is not int or not 1 <= number <= len(ideas):
        number = None

    # If the idea is already explicitly selected in board.selected and we just need to launch/retry prototype.html,
    # never loop back into re-comparing all options.
    if type(board.get("selected")) is int and 1 <= board["selected"] <= len(ideas):
        if choose_only or not delegated(room):
            idea = ideas[board["selected"] - 1]
            event = engine.orchestrator_announce(
                room,
                f"La idea elegida es **{idea['name']}**. Escribe «Sigue» o «Crea el prototipo» cuando quieras arrancarlo.",
                reply=message_id,
                evidence={"kind": "idea_selected", "choice": board["selected"]},
            )
            engine._notify(on_progress)
            return {"orchestrated": True, "action": "idea_selected", "event_id": event}
        try:
            return engine._start_idea_prototype(
                room, board, board["selected"], message_id=message_id, request_id=request_id,
                on_progress=on_progress, paperclip_client=pclient, hermes_client=hclient,
            )
        except (ValueError, OSError, RuntimeError) as exc:
            return record_prototype_failure(room, board, exc, reply_to=message_id, on_progress=on_progress)

    why = "Conservo la idea ya elegida para no reabrir una decisión tomada."
    sources = []
    assessment = board.get("engineering_assessment") or {}
    if not assessment:
        start = engine.orchestrator_announce(
            room,
            "Pido a Ingeniería que compare qué idea se puede demostrar antes en un prototipo local.",
            reply=message_id,
            evidence={"kind": "coverage_assigned", "skill": "Ingeniería de software"},
        )
        try:
            advice = engine.consult_specialist(
                room,
                skill="Ingeniería de software",
                reason="Contrastar la viabilidad de un prototipo desde cero antes de construir.",
                question=(
                    "Compara las opciones. Recomienda por número el flujo más pequeño que pueda demostrarse con un HTML local, "
                    "sin servicios externos. En lugar de pedir aclaraciones al propietario, señala qué se puede simular."
                ),
                deliverable="Recomendación técnica y prueba mínima.",
                evidence_text=ideation.show_ideas(ideas),
                reply_to=start,
                task_scope=False,
                visible=False,
                existing=teams.covering_agent(list((pc.get("agent_map") or {}).values()), "engineering"),
                on_progress=on_progress,
                paperclip_client=pclient,
                hermes_client=hclient,
            )
            assessment = dict(name=advice["name"], summary=advice["result"][:850], event=advice["event_id"])
            board["engineering_assessment"] = assessment
        except (ValueError, OSError, RuntimeError) as exc:
            why = "La consulta técnica no terminó; limito la prueba a un único flujo local reversible."
            engine.orchestrator_announce(
                room,
                f"Ingeniería no pudo completar la comparación ({str(exc)[:140]}); continuo con criterio de prototipo mínimo reversible.",
                reply=start,
                evidence={"kind": "coverage_unavailable", "skill": "Ingeniería de software"},
            )
    if assessment:
        sources.append(assessment)
    if number is None:
        try:
            decision = engine.consult_specialist(
                room,
                skill="Coordinación",
                reason="El propietario delegó elegir el próximo paso.",
                question=(
                    "Elige la idea más fácil de comprobar con un HTML local y un único flujo. No le pidas decidir al propietario. "
                    "No se autoriza infraestructura, cuentas, datos reales ni servicios externos. Devuelve SOLO JSON "
                    '{"choice":2,"why":"por qué esta opción y qué comprobación aporta"} con el número correcto.'
                ),
                deliverable="Elección y razón técnica.",
                evidence_text=ideation.show_ideas(ideas) + "\nIngeniería: " + assessment.get("summary", ""),
                reply_to=message_id,
                task_scope=False,
                visible=False,
                existing={"name": engine.ORCHESTRATOR_NAME, "requested_model": engine.room_master_model(room)},
                on_progress=on_progress,
                paperclip_client=pclient,
                hermes_client=hclient,
            )
            parsed = ideation.parse_decision(decision["result"], len(ideas))
            number, why = parsed if parsed else (None, "No hubo un dictamen estructurado; priorizo una prueba local reversible.")
        except (ValueError, OSError, RuntimeError):
            why = "No hubo un dictamen utilizable; priorizo una prueba local reversible en vez de detener el proyecto."
    if number is None:
        number = min(range(1, len(ideas) + 1), key=lambda i: len(ideas[i - 1]["prototype"]))
    idea = ideas[number - 1]
    board.update(selected=number, next_question="")
    pc["dialogue_anchor"] = None
    memory.remember_room(
        room.store,
        room.id,
        f"MASTER IA eligió {idea['name']} por delegación. {why}",
        author=engine.ORCHESTRATOR_NAME,
        kind="idea_decision",
        ref=str(message_id or ""),
    )
    event = engine.orchestrator_announce(
        room,
        f"Decisión: **{idea['name']}**. {why}",
        reply=message_id,
        evidence={"kind": "idea_selected", "choice": number},
        sources=sources,
    )
    engine._notify(on_progress)
    if choose_only or not delegated(room):
        return {"orchestrated": True, "action": "idea_selected", "event_id": event}
    try:
        return engine._start_idea_prototype(
            room, board, number, message_id=event, request_id=request_id, on_progress=on_progress,
            paperclip_client=pclient, hermes_client=hclient,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        return record_prototype_failure(room, board, exc, reply_to=event, on_progress=on_progress)


def reserve_pending_idea(room):
    """Recover once an explicit owner instruction that an older build only answered in prose."""
    from . import paperclip_engine as engine
    from .automation import delegated

    pc = engine._pc(room)
    board = pc.get("idea_board") or {}
    if (not delegated(room) or not board.get("ideas") or board.get("prototype_issue") or pc.get("chat_run")
            or pc.get("specialist_run") or engine._active_repo_task(room)[1]):
        return None
    owner = next((e for e in reversed(room.events(16)) if e.get("human") and not e.get("personal_dot")), None)
    if (not owner or owner["id"] <= (board.get("event_id") or 0) or not ideation.delegate_choice(owner["text"])
            or board.get("resume_message") == owner["id"]):
        return None
    board["resume_message"] = owner["id"]
    room.save()
    return owner


def retry_blocked_prototype_due(room):
    """Fast local predicate telling the background loop when an auto-retry is due."""
    from . import paperclip_engine as engine

    if room.d.get("blocked"):
        return False
    pc = engine._pc(room)
    if pc.get("chat_run") or pc.get("specialist_run") or engine._active_repo_task(room)[1]:
        return False
    board = pc.get("idea_board") or {}
    selected = board.get("selected")
    ideas = board.get("ideas") or []
    if not board.get("prototype_retry_pending") or board.get("prototype_issue"):
        return False
    if type(selected) is not int or not 1 <= selected <= len(ideas):
        return False
    if int(board.get("prototype_retry_count") or 0) >= 5:
        return False
    return time.time() >= int(board.get("prototype_retry_after") or 0)


def retry_blocked_prototype(room, *, on_progress=None, paperclip_client=None, hermes_client=None):
    """Retry a previously blocked prototype launch automatically once Paperclip is reachable again."""
    from . import paperclip_engine as engine

    with engine._repo_lock(room.d["common"]):
        if not retry_blocked_prototype_due(room):
            return {"retried": False, "reason": "not_due"}
        pc = engine._pc(room)
        board = pc.get("idea_board") or {}
        number = board["selected"]
        pclient, hclient = engine.make_clients(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
        if paperclip_client is None:
            pclient.timeout = min(float(getattr(pclient, "timeout", 20.0)), 3.0)
        try:
            pclient.health()
        except (PaperclipError, OSError, RuntimeError) as exc:
            count = int(board.get("prototype_retry_count") or 0) + 1
            board["prototype_retry_count"] = count
            delay = min(120, 15 * (2 ** (count - 1)))
            board["prototype_retry_after"] = int(time.time()) + delay
            board["prototype_block"] = str(exc)[:220] if isinstance(exc, ValueError) else "Comprueba la conexión con Paperclip."
            if count >= 5:
                board["prototype_retry_pending"] = False
                room.save()
                engine.orchestrator_announce(
                    room,
                    f"Agoté los 5 reintentos automáticos sin conexión con Paperclip ({board['prototype_block']}). "
                    "Cuando el servicio esté operativo, escribe «Sigue» para lanzar el prototipo.",
                    evidence={"kind": "prototype_blocked", "retry_pending": False},
                )
                engine._notify(on_progress)
            else:
                room.save()
            return {"retried": False, "reason": "paperclip_unavailable", "count": count}

        board["prototype_retry_pending"] = False
        room.save()
        try:
            res = engine._start_idea_prototype(
                room,
                board,
                number,
                message_id=None,
                request_id=f"auto-retry-proto-{room.id[:8]}-{board.get('event_id', 0)}-{int(board.get('prototype_retry_count') or 0)}",
                on_progress=on_progress,
                paperclip_client=pclient,
                hermes_client=hclient,
            )
            return {"retried": True, "result": res}
        except (ValueError, OSError, RuntimeError) as exc:
            return {"retried": False, **record_prototype_failure(room, board, exc, on_progress=on_progress)}


def discover_products(room, text, message_id, progress, pclient, hclient, *, engineering=False):
    """Run product discovery and synthesize options through MASTER IA without leaving silent gaps."""
    from . import paperclip_engine as engine

    pc = engine._pc(room)
    engine._remember_owner(room, text, message_id)
    pc["last_proposal"] = None
    pc.pop("idea_board", None)
    agents = list((pc.get("agent_map") or {}).values())
    rationale = "Buscas ideas de aplicación, no una revisión del código existente."
    peer = "Ingeniería de software" if engineering else "Marketing"
    opening = engine.orchestrator_announce(
        room,
        rationale + f" Convoco a Producto para proponer opciones y a {peer} para compararlas.",
        reply=message_id,
        evidence={"kind": "idea_discovery"},
    )
    try:
        product = engine.consult_specialist(
            room,
            skill="Producto",
            reason=rationale,
            question=ideation.PROMPT,
            deliverable="Ideas concretas que resuelvan problemas distintos y se puedan probar en pequeño.",
            evidence_text=text[:1500],
            reply_to=opening,
            task_scope=False,
            product_ideas=True,
            visible=False,
            existing=chat_dialogue.covering_specialist(agents, "product"),
            on_progress=progress,
            paperclip_client=pclient,
            hermes_client=hclient,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        question = "¿A qué público quieres ayudar con la aplicación? Dime eso para acotar la próxima ronda de ideas."
        event = engine.orchestrator_announce(
            room,
            f"Producto no completó la consulta. {str(exc)[:180]}\n\n{question}",
            reply=opening,
            evidence={"kind": "idea_discovery_blocked"},
        )
        pc["dialogue_anchor"] = {"event_id": event, "question": question}
        room.save()
        engine._notify(progress)
        return []
    idea_list = product["ideas"]
    if not idea_list:
        engine.reply_as_master(
            room,
            text=text,
            message_id=message_id,
            on_progress=progress,
            synthesis=(product["result"], "No hay una lista estructurada todavía; concreta una pregunta de alcance."),
            paperclip_client=pclient,
            hermes_client=hclient,
        )
        return []
    question = engine._idea_question(idea_list)
    pc["idea_board"] = {"ideas": idea_list, "event_id": opening, "selected": None, "next_question": question}
    room.save()
    try:
        market = engine.consult_specialist(
            room,
            skill=peer,
            reason="Comparar las ideas de Producto antes de elegir.",
            question=(
                "Recomienda una idea por número según su viabilidad desde cero. Define una interacción que ya sirva "
                "para probar el valor, qué puedes simular en el prototipo y qué falta antes de construir una versión real."
                if engineering
                else "Recomienda una de estas ideas por número. Explica por qué atraería a sus primeros usuarios, su mayor riesgo y cómo comprobar el interés en una semana. No inventes datos de mercado."
            ),
            deliverable="Recomendación comparativa y primer experimento verificable.",
            evidence_text=product["result"],
            reply_to=opening,
            task_scope=False,
            visible=False,
                existing=teams.covering_agent(agents, "engineering" if engineering else "marketing"),
            on_progress=progress,
            paperclip_client=pclient,
            hermes_client=hclient,
        )
    except (ValueError, OSError, RuntimeError):
        market = {"result": f"La valoración de {peer} no está disponible. Recomienda según facilidad de prueba sin atribuir un dictamen."}
    if engineering and market.get("event_id"):
        pc["idea_board"]["engineering_assessment"] = dict(name=market["name"], summary=market["result"][:850], event=market["event_id"])
    answer = engine.reply_as_master(
        room,
        text=text,
        message_id=message_id,
        on_progress=progress,
        synthesis=(ideation.show_ideas(idea_list), market["result"]),
        sources=[
            dict(name=record["name"], summary=record["result"][:750], event=record["event_id"])
            for record in (product, market)
            if "event_id" in record
        ],
        paperclip_client=pclient,
        hermes_client=hclient,
    )
    pc["idea_board"]["event_id"] = answer["event_id"]
    room.save()
    engine._notify(progress)
    return idea_list
