"""One explicit transition from an empty Studio project to a scoped Paperclip task."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading

from dotkit.validators import valid_scope_path
from . import automation, opencode_executor, opencode_settings, paperclip_engine as engine, teams
from .gitops import git, valid_relpath
from .store import check, safe
from .studio_templates import fold


_guard = threading.Lock()
_planning = set()
_CONTINUE = re.compile(r"^(?:(?:@?dekaz|@?equipo|@?master[ _-]?ia)[, ]+)?(?:sigue|implementa el primer hito)$")
# These are source names, never provider-supplied commands, manifests or build hooks.
_PY = ("app.py", "model.py", "storage.py", "logic.py", "test_app.py")
_WEB = ("index.html", "style.css", "app.js", "game.js", "data.json")


def product_base(room):
    """Keep the original manifest. Only reviewed documentation may advance its baseline."""
    project = room.d.get("studio_project") or {}
    if project.get("kind") != "scaffold":
        return None
    from . import studio_projects
    revision = project.get("sha")
    for task in (room.d.get("paperclip") or {}).get("history") or ():
        if not (task.get("integrated_sha") or task.get("deliveries")):
            continue
        tip = task.get("integrated_sha")
        if (not revision or not tip or task.get("base_sha") != revision
                or not teams.needs_studio_implementation(room, tip)):
            return None
        try:
            if studio_projects._reviewed_task(room, tip) is not task:
                return None
        except (ValueError, KeyError, TypeError, OSError, subprocess.TimeoutExpired):
            return None
        revision = tip
    return revision


def continuing_product(room):
    """An idle autonomous chain can be waiting for its first source file after a docs integration."""
    chain = (room.d.get("paperclip") or {}).get("auto_chain") or {}
    tip = chain.get("last_sha")
    return bool(tip and tip != (room.d.get("studio_project") or {}).get("sha") and tip == product_base(room))


def product_pending(room):
    base = product_base(room)
    return bool(base and teams.needs_studio_implementation(room, base))


def _idle(room):
    d = room.d
    pc = d.get("paperclip") or {}
    chain = pc.get("auto_chain") or {}
    review = pc.get("pending_review") or {}
    if (room.engine() != "paperclip" or (d.get("studio_project") or {}).get("kind") != "scaffold"
            or any(d.get(k) for k in ("blocked", "work", "pending", "job", "draft", "studio_draft"))
            or any(pc.get(k) for k in ("active_task", "chat_run", "pending_requests", "last_proposal",
                                      "milestone_queue", "service_chat_queue", "duel_offer", "pending_approvals"))
            or review.get("state") not in (None, "completed", "cancelled")
            or any(chain.get(k) for k in ("paused", "finishing", "release"))
            or (chain.get("active") and not continuing_product(room))):
        return False
    for other in list(room.store.rooms.values()):
        if other.d.get("common") != d.get("common"):
            continue
        board = other.d.get("paperclip") or {}
        if board.get("active_task"):
            return False
        if any(t.get("integrated_sha") or t.get("deliveries") for t in (board.get("history") or [])) and (
                other is not room or not product_base(room)):
            return False
    return True


def can_start(room):
    return bool(room and _idle(room) and not room.d["paperclip"].get("specialist_run"))


def eligible(room, text):
    clean = re.sub(r",\s*no\?+[.!]*$", "", fold(text or "").strip(" .!"))
    return bool(_CONTINUE.fullmatch(clean) and can_start(room))


def _technology(goal):
    text = fold(goal)
    if re.search(r"\b(?:movil|android|ios|iphone|swift|kotlin|flutter|electron|unity|godot|csharp|rust|java|react|angular|vue|typescript)\b", text):
        raise ValueError("Este destino necesita un SDK y una prueba de arranque compatibles. Conservé el proyecto para preparar ese entorno.")
    if teams.studio_implementation(goal) in ("game", "frontend"):
        check(shutil.which("node"), "Falta Node.js para comprobar la sintaxis de la primera versión.")
        return _WEB, "html_markup"
    return _PY, "python_compile"


def _authorization(room):
    check(automation.delegated(room), "Activa la delegación antes de encargar el primer hito.")
    config = opencode_settings.public_settings(room)
    check(config["enabled"] and config["use_hermes"], "Activa OpenCode con Hermes en las conexiones de esta sala.")
    grant = config["consent"]
    scope = opencode_settings.session_scope(room)
    check(grant.get("approved") is True and grant.get("data_scope", {}).get("code") is True and scope,
          "Autoriza en esta sala el envío del objetivo y el código a NVIDIA Build.")
    check(config["has_key"], "Configura la clave de NVIDIA Build.")
    try:
        opencode_executor._binary_command(config.get("binary_path", ""))
    except opencode_executor.ExecutorError:
        raise ValueError("Falta el ejecutable de OpenCode. Comprueba su ruta en Conexiones.") from None
    check(not room.d["paperclip"].get("pending_approvals"), "El alta del equipo requiere aprobación en Paperclip.")
    return scope


def _revision(room, project):
    base = product_base(room)
    check(project.get("path") == room.root and git(room.root, "symbolic-ref", "HEAD") == "refs/heads/main"
          and base and git(room.root, "rev-parse", "HEAD") == base
          and (base == project["sha"] or git(room.root, "merge-base", project["sha"], base) == project["sha"])
          and not git(room.root, "status", "--porcelain", "--untracked-files=all"),
          "El proyecto cambió desde su creación. Revisa la versión actual antes de elegir archivos nuevos.")
    return base


def _unique(pairs):
    check(len(dict(pairs)) == len(pairs), "Campo repetido")
    return dict(pairs)


def _proposal_text(value, size):
    safe(value, size)
    check(not re.search(r"\b(?:(?:ganancias?|ingresos?|dinero|rentabilidad|beneficios?) (?:garantizad\w*|asegurad\w*)"
                        r"|(?:garantiza\w*|asegura\w*) (?:ganar|ingresos?|ganancias?|rentabilidad|beneficios?))\b",
                        fold(value)), "El primer hito no puede prometer resultados económicos.")


def _plan(room, raw, allowed, test_kind):
    plan = json.loads(safe(raw, 4000), object_pairs_hook=_unique)
    check(isinstance(plan, dict) and set(plan) == {"title", "criteria", "paths", "test"}, "Plan incompleto")
    _proposal_text(plan["title"], 200)
    criteria, paths, test = plan["criteria"], plan["paths"], plan["test"]
    check(isinstance(criteria, list) and 1 <= len(criteria) <= 4, "Faltan criterios")
    for item in criteria:
        _proposal_text(item, 280)
    check(isinstance(test, dict) and set(test) == {"kind", "input", "expected"} and test["kind"] == test_kind,
          "Prueba incompatible")
    _proposal_text(test["input"], 160)
    _proposal_text(test["expected"], 160)
    check(isinstance(paths, list) and 1 <= len(paths) <= 5 and paths[0] == allowed[0], "Falta el archivo principal")
    taken = {p.name.casefold() for p in Path(room.root).iterdir()}
    for path in paths:
        check(path in allowed and valid_scope_path(path) and valid_relpath(path) and path.casefold() not in taken
              and not os.path.lexists(Path(room.root) / path), "El destino no es un archivo nuevo autorizado")
        taken.add(path.casefold())
    return plan


def _contrast(raw):
    response = json.loads(safe(raw, 1200), object_pairs_hook=_unique)
    check(isinstance(response, dict) and response.get("decision") in ("ready", "revise"), "Falta la valoración.")
    keys = {"decision", "reason"}
    if response["decision"] == "ready":
        keys.add("criterion")
    check(set(response) == keys, "Contraste incompleto.")
    for key in keys - {"decision"}:
        _proposal_text(response[key], 280)
    return response


def _planning_pair(room, objective, principal, paperclip_client, hermes_client, authorized):
    """Resolve the actual implementer; leave the code reviewer independent and untouched."""
    pc = room.d["paperclip"]
    coordinator = {"name": engine.ORCHESTRATOR_NAME}
    if not room.d.get("managed_team") and not pc.get("agent_map"):
        # Headless callers without a room roster still delegate identity binding to submit_request.
        return coordinator, None, None
    excluded = ()
    if room.d.get("managed_team"):
        brief = room.state()[1]["config"]["brief"]
        excluded = brief.get("exclude") or ()
        if teams.studio_implementation(objective) not in brief["needs"]:
            # Migrate existing README-only rooms once, at an idle task boundary.
            teams.reassess(room, objective=objective if objective != brief.get("objective") else "")
        if engine.team_sync_needed(room) or not pc.get("project_id") or not pc.get("company_id"):
            check(authorized(), "El encargo cambió durante la preparación del equipo.")
            engine.sync_team(room, paperclip_client=paperclip_client, hermes_client=hermes_client)
    owner, reviewer = engine._resolve_roles(pc, path=principal, goal=objective)
    skills = ({"frontend", "prototype-web", "game"} if principal == _WEB[0] else
              {"software", "backend", "developer", "engineering"})
    labels = {owner["profile_id"], owner.get("role_profile_id"), *(owner.get("skills") or [])} if owner else set()
    families = {teams.SPECIALTIES[key][1] for key in labels if key in teams.SPECIALTIES}
    check(owner and reviewer and not pc.get("pending_approvals") and skills.intersection(labels | families),
          "Falta un responsable técnico o un revisor.")
    product = coordinator if "product" in excluded else engine.consultation_companion(room, "product")
    if product["name"] == owner["name"] or product.get("agent_id") == owner["agent_id"]:
        product = coordinator
    return product, owner, reviewer


def _show_advice(room, record, actor, text, reply, on_progress):
    """Render validated fields only. The original JSON stays in the internal event."""
    coordinator = actor["name"] == engine.ORCHESTRATOR_NAME
    event_id = engine.emit_evidence_message(
        room, actor["name"], text, kind="studio_proposal" if coordinator else "specialist_advice",
        evidence={"run_id": record["run_id"], "revision": record["revision"], "read_only": True,
                  "skill": record["skill"], "source": record.get("event_id")},
        key="studio-advice-" + record["run_id"], reply=reply, specialist=not coordinator,
        orchestrator=coordinator, member="master-ia" if coordinator else actor.get("member_id"),
        profile=actor.get("role") or record["skill"], model=record.get("model"),
        provider=actor.get("provider") or engine.room_llm_provider(room),
        avatar=actor.get("avatar"), color=actor.get("color"))
    engine._notify(on_progress)
    return event_id


def _result(room, receipt, state, detail, on_progress, sub=None):
    pc = room.d["paperclip"]
    receipt.update(state=state, text=detail)
    action = {"submitted": "submitted", "cancelled": "handoff_cancelled"}.get(state, "handoff_pending")
    receipt["action"] = action
    pc.setdefault("studio_handoff_receipts", {})[receipt["key"]] = dict(action=action, text=detail)
    room.save()
    room.event("Dekaz", detail, coordination=True, reply=receipt["message_id"], key=receipt["key"] + ":" + state,
               evidence=dict(kind="studio_handoff", state=state, revision=receipt["revision"],
                             issue_id=receipt.get("issue_id"), run_id=receipt.get("run_id"),
                             contrast_run_id=receipt.get("contrast_run_id")))
    engine._notify(on_progress)
    return dict(orchestrated=True, action=action, result=sub or {}, text=detail)


def start(room, *, message_id, request_id, origin_channel="master", on_progress=None, instruction="",
          paperclip_client=None, hermes_client=None):
    """Define and challenge one small product hypothesis before reserving a new-file task."""
    pc = room.d["paperclip"]
    project = dict(room.d.get("studio_project") or {})
    common = room.d["common"]
    check(bool(request_id or message_id), "El primer hito necesita una petición identificada.")
    key = "studio-handoff-" + sha256(json.dumps([room.id, origin_channel, request_id or message_id]).encode()).hexdigest()
    epoch = pc.get("control_epoch", 0)
    with _guard:
        old = (pc.get("studio_handoff_receipts") or {}).get(key)
        if old:
            return dict(orchestrated=True, duplicate=True, result={"duplicate": True}, **old)
        if common in _planning or not can_start(room):
            return dict(orchestrated=True, action="handoff_pending", text="Hay otro encargo o decisión pendiente.", result={})
        _planning.add(common)
        receipt = dict(state="planning", key=key, message_id=message_id, revision=product_base(room))
        pc["studio_handoff"] = receipt
        pc.setdefault("studio_handoff_receipts", {})[key] = dict(
            action="handoff_pending", text="El análisis ya se solicitó. Comprueba el estado antes de repetirlo.")
    def current():
        return (room.d.get("paperclip") is pc and not pc.get("specialist_run")
                and pc.get("control_epoch", 0) == epoch and pc.get("studio_handoff") is receipt
                and receipt["state"] == "planning" and room.d.get("studio_project") == project and _idle(room))

    def finish(state, text, sub=None):
        return _result(room, receipt, state, text, on_progress, sub)

    def stopped():
        return finish("cancelled", "El encargo cambió o quedó en pausa. Descarté el análisis sin abrir una tarea.")

    def authorized(*, after_submit=False):
        try:
            return (after_submit or current()) and scope == _authorization(room) and revision == _revision(room, project)
        except (ValueError, OSError, subprocess.TimeoutExpired):
            return False

    def submit(intent, owner, reviewer):
        """Recover the same Paperclip issue if an earlier response was lost."""
        plan = intent["plan"]
        paths = plan["paths"]
        receipt["plan"] = plan
        if not authorized():
            return stopped()
        # Persist before the first possible remote side effect. submit_request looks
        # up the original idempotency key before attempting to open a new issue.
        pc["studio_submission"] = intent
        room.save()
        if not current():
            return stopped()
        try:
            sub = engine.submit_request(
                room, title=plan["title"], criteria=intent["criteria"], path=paths[0], extra_paths=paths[1:],
                create_path=True, expected_base=revision, request_id=intent["key"], message_id=intent["message_id"],
                source_channel=intent["channel"], paperclip_client=paperclip_client, hermes_client=hermes_client)
        except Exception:
            return finish("pending", "Paperclip no confirmó el alta. Al reintentar comprobaré el mismo encargo.")
        task = sub.get("task") or {}
        if sub.get("queued") or not task.get("issue_id"):
            return finish("pending", "El plan está preparado. Paperclip no confirmó un turno disponible.", sub)
        receipt["issue_id"] = task["issue_id"]
        pc.pop("studio_submission", None)
        if (pc.get("control_epoch", 0) != epoch or room.d.get("blocked")
                or (pc.get("auto_chain") or {}).get("paused") or not authorized(after_submit=True)):
            if task is pc.get("active_task") and task.get("state") == "ready":
                engine.pause_task(room, reason="El encargo o su autorización cambió durante el alta en Paperclip.",
                                  paperclip_client=paperclip_client, hermes_client=hermes_client)
            return finish("cancelled", "El encargo cambió durante el alta en Paperclip. El turno queda detenido.")
        assignment = (f"@{owner['name']} preparará el cambio en {', '.join(paths)} y "
                      f"@{reviewer['name']} revisará el código." if owner else
                      "El equipo trabajará en " + ", ".join(paths) + ". Aún faltan la ejecución y la revisión.")
        return finish("submitted", "He abierto el primer hito en Paperclip. " + plan["title"] + ". " + assignment, sub)

    def binding(owner, reviewer):
        return [room.id, common, revision, objective, pc.get("base_url"), pc.get("company_id"), pc.get("project_id"),
                (owner or {}).get("agent_id"), (reviewer or {}).get("agent_id")]

    try:
        room.save()
        try:
            objective = safe(project.get("objective"), 1000)
            pending = pc.get("studio_submission")
            if pending and pending.get("instruction"):
                instruction = pending["instruction"]
            if instruction:
                objective += "\nPetición actual del propietario: " + safe(instruction, 1200)
            allowed, test_kind = _technology(objective)
            scope = _authorization(room)
            revision = _revision(room, project)
            if revision != receipt["revision"]:
                return stopped()
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            return finish("pending", str(exc) if isinstance(exc, ValueError) else "No pude comprobar el proyecto local.")
        if not current():
            return stopped()
        cancelled = pc.get("studio_cancelled_submission")
        if cancelled:
            # A user cancellation cannot confirm whether the remote accepted a timed-out create.
            # Never revive it or issue a second task until that key is accounted for.
            try:
                check(cancelled["binding"][4:7] == [pc.get("base_url"), pc.get("company_id"), pc.get("project_id")],
                      "Cambió la conexión.")
                client = paperclip_client or engine._paperclip_client(room)
                previous = client.find_issue_by_key(pc["project_id"], engine.normalize_request_key(room, cancelled["key"]),
                                                    company_id=pc.get("company_id") or "")
            except Exception:
                return finish("pending", "No pude comprobar si Paperclip registró el encargo cancelado. Revisa la conexión.")
            if previous and previous.get("status") not in ("cancelled", "canceled", "done"):
                return finish("pending", "Paperclip todavía muestra abierto el encargo cancelado. Ciérralo allí antes de reintentar.")
            if not authorized():
                return stopped()
            pc.pop("studio_cancelled_submission", None)
            room.save()
        pending = pc.get("studio_submission")
        if pending:
            with engine._repo_lock(common):
                try:
                    plan = _plan(room, json.dumps(pending["plan"], ensure_ascii=False), allowed, test_kind)
                    pair = (engine._resolve_roles(pc, path=allowed[0], goal=plan["title"])
                            if pending["binding"][-2] else (None, None))
                    check(pending["binding"] == binding(*pair), "El destino cambió.")
                except (KeyError, TypeError, ValueError, OSError, IndexError):
                    return finish("pending", "Hay un alta anterior sin confirmar. Comprueba el encargo en Paperclip "
                                  "antes de cambiar el destino o el equipo.")
                return submit(pending, *pair)
        try:
            product, owner, reviewer = _planning_pair(room, objective, allowed[0], paperclip_client,
                                                     hermes_client, authorized)
        except Exception:
            if not current() or opencode_settings.session_scope(room) != scope:
                return stopped()
            return finish("pending", "Revisa las altas y perfiles en Paperclip. Hace falta un responsable técnico "
                          "y otra persona que revise el código. No he abierto una tarea.")
        if not current():
            return stopped()
        room.event("Dekaz", "Voy a pedir una propuesta pequeña para probar tu idea antes de abrir una tarea.",
                   key=key + ":analysis", coordination=True, reply=message_id)
        engine._notify(on_progress)
        question = ('Devuelve solo JSON estricto {"title":"flujo mínimo y para quién",'
                    '"criteria":["criterio observable"],"paths":["' + allowed[0] + '"],'
                    '"test":{"kind":"' + test_kind + '","input":"ejemplo concreto","expected":"resultado medible"}}. '
                    'Si el objetivo es amplio elige una hipótesis útil que se pueda validar localmente. '
                    'Usa datos ficticios y uno o dos criterios. Sin pagos, promesas de ingresos, '
                    'servicios externos, despliegues, código ni comandos. Archivos nuevos posibles, principal primero. '
                    + ", ".join(allowed))
        if not authorized():
            return stopped()
        options = dict(visible=False, task_scope=False, revision=revision, on_progress=on_progress,
                       paperclip_client=paperclip_client, hermes_client=hermes_client)
        try:
            advice = engine.consult_specialist(
                room, skill="Producto", reason="Definir el primer flujo del proyecto nuevo.",
                question=question, evidence_text=json.dumps({"objective": objective}, ensure_ascii=False),
                deliverable="Un plan JSON acotado y una prueba de aceptación.",
                existing=product, reply_to=message_id, **options)
        except Exception as exc:
            if not current():
                return stopped()
            if isinstance(exc, engine.HermesError) and exc.kind == "model_retired":
                return finish("pending", str(exc))
            return finish("pending", "No pude obtener el análisis de Hermes. Comprueba la conexión antes de reintentar.")
        if not authorized():
            return stopped()
        receipt["run_id"] = advice.get("run_id")
        try:
            plan = _plan(room, advice.get("result"), allowed, test_kind)
        except (ValueError, TypeError, RecursionError, OSError):
            return finish("pending", "Hermes no devolvió un alcance válido con archivos nuevos y una prueba. No abrí tarea.")
        extra_criteria = []
        if owner:
            test = plan["test"]
            detail = (f"Propongo probar esta idea con datos de ejemplo. {plan['title']}. "
                      f"Con «{test['input']}» deberíamos ver «{test['expected']}». "
                      f"@{owner['name']}, ¿es viable y qué caso falta comprobar?")
            proposal_id = _show_advice(room, advice, product, detail, message_id, on_progress)
            if not authorized():
                return stopped()
            try:
                contrast = engine.consult_specialist(
                    room, skill=owner.get("role_profile_id") or owner["profile_id"], existing=owner, reply_to=proposal_id,
                    reason="Contrastar la propuesta de producto antes de implementar.",
                    question=('Comprueba si el flujo es útil, viable para el objetivo y verificable con datos ficticios. '
                              'Rechaza operaciones reales, pagos, promesas de ingresos y despliegues. '
                              'Devuelve solo JSON estricto {"decision":"ready","reason":"por qué es viable",'
                              '"criterion":"otro caso concreto y resultado observable"} o '
                              '{"decision":"revise","reason":"qué falta decidir y por qué"}. '
                              'No afirmes que existe código ni que has ejecutado pruebas.'),
                    evidence_text=json.dumps({"objective": objective, "plan": plan}, ensure_ascii=False),
                    deliverable="Una valoración de viabilidad y un caso límite o un motivo para revisar.",
                    **options)
            except Exception as exc:
                if not current():
                    return stopped()
                if isinstance(exc, engine.HermesError) and exc.kind == "model_retired":
                    return finish("pending", str(exc))
                return finish("pending", "Queda pendiente el contraste técnico. Comprueba Hermes antes de reintentarlo.")
            if not authorized():
                return stopped()
            try:
                assessment = _contrast(contrast.get("result"))
                check(contrast.get("run_id") and contrast["run_id"] != receipt["run_id"], "Falta el segundo turno.")
            except (TypeError, ValueError, RecursionError):
                return finish("pending", "El contraste técnico quedó incompleto. No he abierto la tarea.")
            receipt["contrast_run_id"] = contrast["run_id"]
            receipt["contrast"] = assessment
            detail = assessment["reason"]
            if assessment["decision"] == "ready":
                extra_criteria.append(assessment["criterion"])
                detail += " Añadiría esta comprobación. " + assessment["criterion"]
            _show_advice(room, contrast, owner, detail, proposal_id, on_progress)
            if not current():
                return stopped()
            if assessment["decision"] != "ready":
                return finish("pending", "La propuesta necesita un ajuste antes de programar. No he abierto una tarea.")
        with engine._repo_lock(common):
            try:
                if not authorized():
                    return stopped()
                plan = _plan(room, advice["result"], allowed, test_kind)
                if owner:
                    assigned, verifier = engine._resolve_roles(pc, path=allowed[0], goal=plan["title"])
                    if (not assigned or assigned["agent_id"] != owner["agent_id"]
                            or not verifier or verifier["agent_id"] != reviewer["agent_id"]):
                        return stopped()
            except (ValueError, TypeError, OSError, subprocess.TimeoutExpired):
                return stopped()
            test = plan["test"]
            if owner:
                extra_criteria.append("El flujo funciona localmente con datos ficticios, sin pagos, promesas "
                                      "de ingresos, servicios externos ni despliegue.")
            criteria = [*plan["criteria"], *extra_criteria,
                        "Prueba con " + test["input"] + ". Se espera " + test["expected"]]
            return submit(dict(key=key, message_id=message_id, channel=origin_channel, plan=plan, criteria=criteria,
                               instruction=instruction,
                               binding=binding(owner, reviewer)), owner, reviewer)
    finally:
        with _guard:
            _planning.discard(common)
