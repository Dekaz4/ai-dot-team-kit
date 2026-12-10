"""MASTER IA local orchestrator: unified intent routing, direct execution & autonomous cycle chaining."""
import json
import re
import time

from dotkit.validators import valid_scope_path
from . import chat_dialogue, ideation, ideation_flow, memory, teams, workspec
from .store import check

ORCHESTRATOR_NAME = "MASTER IA"

_PROCEED_RE = re.compile(
    r"^(?:@?master[\s_-]*ia[,:\s]+)?(?:"
    r"sigue(?: con (?:eso|ello|el prototipo|la mejora))?|"
    r"contin[uú]a(?: con (?:eso|ello|el prototipo|la mejora))?|"
    r"avanza(?: con (?:eso|ello|el proyecto))?|"
    r"reintenta(?:r)?(?: el prototipo)?|"
    r"retoma(?:r)?(?: eso| el prototipo)?|"
    r"empieza|arranca|l[aá]nzalo|"
    r"construye(?: el prototipo)?|haz el prototipo|crea el prototipo|"
    r"dale|hazlo|adelante|"
    r"aplica(?: eso|lo| los cambios)?|implementa(?: eso|lo| los cambios)?|"
    r"ejecuta(?: eso|lo| lo acordado)?|ponlo en marcha|procede|sigue adelante|adelante con ello"
    r")[.!?\s]*$",
    re.I,
)
_AUTONOMOUS_ACTION_RE = re.compile(
    r"(?i)\b(?:busca mejoras|mejora(?:r|lo|s)?|arregla(?:r|lo)?|corrige|corregir|"
    r"actualiza(?:r|lo)?|optimiza(?:r|lo)?|a[ñn]ade|a[ñn]adir|implementa(?:r|lo)?|"
    r"aplica(?:r|lo)?|limpia(?:r|lo)?|refactoriza(?:r)?|normaliza(?:r|lo)?|"
    r"cambia(?:r|lo)?|modifica(?:r|lo)?|ajusta(?:r|lo)?|crea(?:r|lo)?)\b"
)
_PURE_QUESTION_RE = re.compile(
    r"(?i)^\s*¿?(?:c[oó]mo|d[oó]nde|por qu[eé]|cu[aá]l(?:es)?|qu[eé] hace|qu[eé] pasa|expl[ií]came)\b"
)
_PRODUCT_SUBJECT_RE = re.compile(r"\b(?:app|aplicacion|proyecto|producto|prototipo|herramienta)\b")
_UTILITY_RE = re.compile(
    r"\b(?:si\s+(?:de verdad\s+|realmente\s+)?(?:es util|sirve|aporta valor)|"
    r"(?:no (?:me )?parece|no (?:creo|veo) que (?:sea|es)|no es)\s+util|"
    r"(?:es|sea)\s+(?:de verdad\s+)?util|que tan util|para que sirve|sirve de algo|que problema resuelve|"
    r"(?:vale|merece) la pena|(?:alguien|la gente|los usuarios) (?:la |lo )?usaria[n]?|utilidad real|"
    r"aporta (?:algun )?valor)\b"
)
_BARE_IMPROVEMENT_RE = re.compile(r"(?:@(?:equipo|master_ia|master-ia)[,: ]+)?busca(?:d)? mejoras[.!? ]*")
_DUEL_CMD_RE = re.compile(
    r"(?i)\b(?:duelo(?:\s+a/?b)?|compara(?:d|r)?\s+(?:2|dos)\s+(?:enfoques|propuestas|opciones)|"
    r"que\s+cada\s+uno\s+(?:construya|haga|implemente)\s+su\s+(?:propuesta|enfoque|versi[oó]n)|"
    r"lanza(?:r)?\s+(?:el\s+)?duelo)\b"
)


_COMMIT_NOUN = r"(?:(?:un|el|este)\s+)?commit\b"
_COMMIT_ORDER = re.compile(
    r"(?:^|[.!;,:]\s*|\b(?:y|luego|despues|entonces|pero)\s+)"
    r"(?:\s*(?:@[\w-]+|por favor)[,: ]+)*"
    r"(?:haz|haced|crea|cread|genera|generad|prepara|preparad)\s+" + _COMMIT_NOUN
)
_NO_COMMIT = re.compile(
    r"\b(?:sin\s+(?:(?:hacer|crear|preparar)\s+)?|"
    r"no\s+(?:(?:quiero|queremos)\s+(?:que\s+)?)?"
    r"(?:hagas?|hagais|hagan|hacer|haced|crees|creeis|creen|crear|cread|prepares|prepareis)\s+)"
    r"(?:(?:un|el|ningun)\s+)?commits?\b"
)
_GITHUB_REPO_LINK = re.compile(
    r"(?<![\w./@-])(?:https?://|ssh://git@|git@)?github\.com[/:]"
    r"([a-z0-9][a-z0-9-]*/[a-z0-9_.-]+)", re.I
)


def forbids_commit(text):
    return bool(_NO_COMMIT.search(ideation._plain(text or "")))


def requests_commit(text):
    line = ideation._plain(text or "").strip()
    return bool(_COMMIT_ORDER.search(line) and not _NO_COMMIT.search(line)
                and "?" not in line and "¿" not in line and not _PURE_QUESTION_RE.search(line))


def check_commit_target(room, text, message_id):
    """Compare GitHub references with the local fetch origin before starting project work."""
    from . import github, paperclip_engine as engine
    if not requests_commit(text):
        return None
    repos = {name.rstrip(".").removesuffix(".git").casefold() for name in _GITHUB_REPO_LINK.findall(text)}
    if not repos:
        return None
    linked = github.linked_repository(room.root)
    if linked and repos == {linked.casefold()}:
        return None
    shown = ", ".join(sorted(repos))
    detail = f"Esta sala está vinculada a {linked}." if linked else "La sala carece de un repositorio GitHub identificable en origin."
    event = engine.orchestrator_announce(
        room, f"{detail} Para preparar el commit solicitado en {shown}, abre o vincula la sala de ese repositorio.",
        reply=message_id, evidence={"kind": "repository_mismatch", "requested": sorted(repos), "linked": linked},
        key=f"pc-target-{room.id}-{message_id}" if message_id is not None else None,
    )
    return {"orchestrated": True, "action": "repository_mismatch", "event_id": event, "replies": []}


def _utility_question(text, project):
    line = " ".join(ideation._plain(text).split())
    return bool(_UTILITY_RE.search(line) and (
        _PRODUCT_SUBJECT_RE.search(line)
        or (project and re.search(rf"(?<!\w){re.escape(ideation._plain(project))}(?!\w)", line))
        or re.fullmatch(r"(?:y\s+)?(?:es util|sirve de algo|para que sirve|vale la pena|no (?:me parece|es) util)[.?! ]*", line)
    ))


def _utility_request(room, text, message_id):
    if direct_agent(room, text, message_id):
        return None
    project = room.d["name"]
    if _utility_question(text, project):
        return text
    if not message_id or not _BARE_IMPROVEMENT_RE.fullmatch(ideation._plain(text).strip()):
        return None
    # A generic follow-up can still be about value. An explicit code request keeps its own route.
    events = room.events(35)
    message = next((e for e in events if e["id"] == message_id), {})
    parent = next((e for e in reversed(events)
                   if e["id"] < message_id and e.get("human") and not e.get("personal_dot")
                   and not _BARE_IMPROVEMENT_RE.fullmatch(ideation._plain(e["text"]).strip())), {})
    if parent and 0 <= message.get("at", 0) - parent["at"] <= 1200 and _utility_question(parent["text"], project):
        return parent["text"] + "\nSeguimiento del propietario: " + text
    return None


def review_product_utility(room, text, *, message_id, on_progress=None, on_delta=None,
                           paperclip_client=None, hermes_client=None):
    """Ask a separate product/UX voice for a read-only, evidence-based critique."""
    from . import paperclip_engine as engine

    if message_id:
        previous = next((e for e in reversed(room.events(90)) if e.get("reply") == message_id
                         and (e.get("evidence") or {}).get("kind") == "product_verdict"), None)
        if previous:
            return {"orchestrated": True, "action": "product_review", "event_id": previous["id"]}

    pc = engine._pc(room)
    roster = [p for p in (pc.get("agent_map") or {}).values() if not p.get("approval_required")]
    profile = teams.covering_agent(roster, "product")
    key, skill = "product", "Producto"
    if not profile:
        profile = teams.covering_agent(roster, "ux")
        if profile:
            key, skill = "ux", "UX y accesibilidad"
    advisor = engine.consultation_companion(room, key, profile)
    name = advisor["name"]
    revision, _, snippets = engine._chat_evidence(room, f"{text}\nREADME.md\nprototype.html\nindex.html", include_source=True)
    # Keep the use case and prototype ahead of unrelated implementation details.
    snippets = sorted(snippets, key=lambda s: {"readme.md": 0, "prototype.html": 1, "index.html": 1}.get(
        s["path"].rsplit("/", 1)[-1].casefold(), 2))[:3]
    files = [s["path"] for s in snippets]
    start = engine.orchestrator_announce(
        room, f"@{name} ({skill}), cuestiona si esta app le ahorra algo a alguien frente a lo que ya hace sin ella. "
        "Quiero una crítica honesta, no otra lista de funciones.",
        reply=message_id, evidence={"kind": "product_review_started", "revision": revision, "files": files},
        key=f"utility-start-{room.id}-{message_id}" if message_id else None,
    )
    engine._notify(on_progress)
    consulted = False
    sources = []
    try:
        advice = engine.consult_specialist(
            room, skill=skill, existing=advisor, reason="El propietario pone en duda la utilidad real de la app.",
            question=("Actúa como una segunda opinión escéptica. Di primero si hay un problema concreto y para quién; contrasta "
                      "la app con la alternativa más sencilla, incluida no usarla. Si el beneficio no compensa la fricción, dilo. "
                      "Separa lo que se ve en el prototipo de lo que falta medir con personas; un clic no prueba un resultado real. "
                      "Da una prueba pequeña y un criterio para abandonar o replantear. No inventes resultados ni propongas editar código. "
                      "Responde en 1–3 frases, en texto natural."),
            deliverable="Una objeción concreta y un criterio para decidir si merece seguir.",
            evidence_text=json.dumps({"solicitud": text[:620], "proyecto": room.d["name"], "revision": revision,
                "muestras": [{**s, "content": s["content"][:780]} for s in snippets]}, ensure_ascii=False),
            reply_to=start, revision=revision, task_scope=False, on_progress=on_progress, on_delta=on_delta,
            paperclip_client=paperclip_client, hermes_client=hermes_client,
        )
        sources = [{"name": name, "summary": advice["result"][:750], "event": advice["event_id"]}]
        consulted = True
    except (ValueError, OSError, RuntimeError):
        pass

    conclusion = ("El diagnóstico de arriba no valida la utilidad. Yo no añadiría funciones por ahora: primero compararía "
                  "el resultado real con y sin la app. Si no mejora lo que la gente ya hace, la replantearía o la descartaría."
                  if consulted else
                  f"No pude completar la consulta con @{name}. La utilidad sigue sin demostrar: que el prototipo funcione no "
                  "dice si alguien lo necesita. Yo no añadiría funciones sin aclarar esa duda.")
    event = engine.orchestrator_announce(
        room, conclusion, reply=message_id,
        evidence={"kind": "product_verdict", "revision": revision, "files": files, "consulted": consulted}, sources=sources,
        key=f"utility-verdict-{room.id}-{message_id}" if message_id else None,
    )
    engine._notify(on_progress)
    return {"orchestrated": True, "action": "product_review", "event_id": event, "result": conclusion}


def m_hash_in_text(text):
    return [m for m in re.findall(r"#([^\s#,;:()\[\]`\"']+)", text or "") if valid_scope_path(m.rstrip("."))]


def is_proceed_command(text):
    return bool(_PROCEED_RE.match((text or "").strip()))


def direct_agent(room, text, message_id=None):
    from . import paperclip_engine as engine

    profiles = list((engine._pc(room).get("agent_map") or {}).values())
    mentions = {x.casefold() for x in re.findall(r"(?<![\w@])@([\w-]+)", text or "")}
    names = {p["name"].casefold() for p in profiles}
    names.update(room.store.members[mid]["name"].casefold() for mid in room.d["members"] if mid in room.store.members)
    if mentions & {"master_ia", "master-ia"}:
        return None
    if mentions & names:
        return next(name for name in sorted(names) if name in mentions)
    if message_id and not mentions:
        events = {e["id"]: e for e in room.events(80)}
        parent = events.get(events.get(message_id, {}).get("reply"), {})
        name = parent.get("author", "").casefold()
        return name if name in names else None
    return None


def use_master_reply(room, text, message_id):
    """Decide if a message is pure owner Q&A for MASTER IA rather than actionable team/orchestrator execution."""
    from . import consult
    from . import paperclip_engine as engine

    clean = (text or "").strip()
    if direct_agent(room, text, message_id) or ideation.requested(text):
        return False
    if re.search(r"(?i)(?<![\w@])@(?:equipo|team|todos)\b", text or ""):
        return False
    # Actionable continuation or improvement requests must trigger execution/team discussion, not a prose essay.
    if is_proceed_command(clean) or requests_commit(clean) or _DUEL_CMD_RE.search(clean):
        return False
    if _AUTONOMOUS_ACTION_RE.search(clean) and not _PURE_QUESTION_RE.search(clean) and not clean.lstrip().startswith("¿"):
        return False
    if (teams.wants_directions(text or "") or ideation_flow.room_phase(room) in ("idea_selected_unstarted", "prototype_retry_pending")) and not engine._active_repo_task(room)[1]:
        if engine._seed_step(room, room.state()[1]["config"], engine._repo_tracked_files(room)):
            return False
    return not consult.requested(text or "")


def remember_owner(room, text, message_id):
    content = " ".join((text or "").split()).strip()[:600]
    if not re.search(r"(?i)\b(?:quiero|queremos|prefiero|mi p[uú]blico|mi objetivo|me interesa|debe|tiene que)\b", content):
        return
    if ideation.clarification(content) or content.endswith("?"):
        return
    try:
        memory.remember_room(room.store, room.id, content, author="MASTER", kind="owner_preference", ref=str(message_id or ""))
    except ValueError:
        pass


def idea_question(ideas):
    options = {1: "1", 2: "1 o 2", 3: "1, 2 o 3"}[len(ideas)]
    return f"¿Con cuál seguimos? Dime {options}. Si ninguna te encaja, dime qué público o problema prefieres explorar."


def reply_as_master(room, *, text, message_id, on_progress=None, on_delta=None, synthesis=None, sources=(), paperclip_client=None, hermes_client=None):
    """One front door for pure owner Q&A or product synthesis; execution goes through orchestrate/team dialogue."""
    from . import paperclip_engine as engine
    from .automation import delegated

    pc = engine._pc(room)
    board = pc.get("idea_board") or {}
    anchor = pc.get("dialogue_anchor") or {}
    pending = (
        board.get("next_question")
        or (idea_question(board["ideas"]) if board.get("ideas") and not board.get("selected") else None)
        or anchor.get("question")
    )
    if pending and ideation.clarification(text):
        event = engine.orchestrator_announce(
            room,
            pending,
            reply=message_id,
            evidence={"kind": "pending_question", "from_event": anchor.get("event_id") or board.get("event_id")},
        )
        engine._notify(on_progress)
        return {"event_id": event, "result": pending, "model": "local-orchestrator"}

    remember_owner(room, text, message_id)
    revision, paths, _ = engine._chat_evidence(room, text, include_source=False)
    config = room.state()[1]["config"]
    roster = [
        {"name": p["name"], "role": p.get("role"), "mode": p.get("role_kind")}
        for p in (pc.get("agent_map") or {}).values()
    ]
    if not roster:
        roster = [
            {"name": room.store.members[mid]["name"], "role": room.store.members[mid]["profile"]}
            for mid in room.d["members"]
            if mid in room.store.members
        ]
    notes = [n["text"] for n in memory.get_room_memory(room.store, room.id, limit=30) if n.get("kind") == "owner_preference"]
    recent = room.events(14)
    here = next((e for e in recent if e["id"] == message_id), {})
    quoted = next((e for e in recent if e["id"] == here.get("reply")), {})
    objective = config["brief"]["objective"]
    context = {
        "message": text[:1000],
        "objective": "" if objective.startswith("Mantener y comprobar las funciones versionadas de ") else objective[:380],
        "owner_preferences": [n[:250] for n in notes[-3:]],
        "pending_question": (pending or "")[:420],
        "replied_message": quoted.get("text", "")[-400:],
        "files": paths[:14],
        "team": roster[:16],
        "active_task": (pc.get("active_task") or {}).get("title"),
        "recent": [
            {"author": e["author"], "text": e["text"][-250:]}
            for e in recent[-5:]
            if not e.get("internal_coordination") and (e.get("human") or e.get("member"))
        ],
    }
    context["professional_coverage"] = [
        {"role": p["skill"], "responsibility": p["responsibility"]}
        for p in teams.coverage(config["brief"])
    ]
    context["next_step"] = engine._seed_step(room, config, paths)
    requested_role = teams.requested_reserve(text, config["brief"]) if not synthesis else None
    if requested_role:
        try:
            support = engine.consult_specialist(
                room,
                skill=requested_role["skill"],
                reason="Consulta dirigida por el propietario al perfil del proyecto.",
                question=("Responde a la pregunta del propietario desde tu especialidad. " + requested_role["responsibility"]),
                deliverable=requested_role["deliverable"],
                evidence_text=json.dumps(context, ensure_ascii=False),
                reply_to=message_id,
                revision=revision,
                task_scope=False,
                visible=False,
                existing=teams.covering_agent(list((pc.get("agent_map") or {}).values()), requested_role["key"]),
                on_progress=on_progress,
                paperclip_client=paperclip_client,
                hermes_client=hermes_client,
            )
            context["specialist_findings"] = support["result"][:650]
            sources = [*sources, dict(name=support["name"], summary=support["result"][:750], event=support["event_id"])]
        except (ValueError, OSError, RuntimeError):
            context["specialist_findings"] = "El perfil convocado no completó la consulta. No le atribuyas conclusiones."
    if pc.get("idea_board"):
        context["current_ideas"] = [i["name"] for i in pc["idea_board"]["ideas"]]
        context["selected_idea"] = pc["idea_board"].get("selected")
    if synthesis:
        ideas_block, market = synthesis
        context.update(recommendation=market[:500], ideas=ideas_block[:1350])
        prompt = (
            "Da tu recomendación concreta sobre las ideas numeradas y por qué, en un párrafo de hasta 100 palabras. "
            "No repitas ni renumeres las ideas. No hagas otra pregunta: el coordinador adjunta la decisión que se necesita."
        )
    else:
        ideas_block = ""
        prompt = (
            "Habla directamente con el propietario del proyecto como su orquestador. Responde tú, no delegues la respuesta ni le pidas que hable con otro agente. "
            "Si pregunta por el equipo de una aplicación que empieza, decide qué rol aporta valor ahora y cuáles esperar. "
            "Si falta una decisión para avanzar, haz tú una sola pregunta concreta. No propongas editar el README o crear archivos como respuesta genérica. "
            "Retoma la pregunta o decisión pendiente y responde en 1–3 frases, unas 45 palabras, sin repetir el contexto. "
            "No digas que has convocado agentes o editado código si el contexto no lo acredita."
        )
    allow_consult = delegated(room) and not synthesis and not requested_role
    if allow_consult:
        prompt += (
            " Con delegación, asume decisiones pequeñas y reversibles. Escala al propietario solo un permiso, "
            "coste o cambio importante de alcance que el equipo no pueda resolver. Si falta una especialidad, "
            'pide una única consulta interna con JSON {"ask_specialist":{"skill":"especialidad","reason":"motivo","question":"pregunta"}}.'
        )
    args = dict(
        skill="Coordinación",
        reason="Respuesta de MASTER IA al propietario.",
        question=prompt,
        deliverable="Respuesta directa y un próximo paso cuando haga falta.",
        reply_to=message_id,
        revision=revision,
        task_scope=False,
        visible=True,
        text_prefix=ideas_block,
        text_suffix=pending if synthesis and board else "",
        sources=sources,
        existing={"name": ORCHESTRATOR_NAME, "requested_model": engine.room_master_model(room)},
        on_progress=on_progress,
        on_delta=on_delta,
        paperclip_client=paperclip_client,
        hermes_client=hermes_client,
    )
    result = engine.consult_specialist(
        room, **args, evidence_text=json.dumps(context, ensure_ascii=False), allow_consultation=allow_consult
    )
    if result.get("consultation"):
        request = result["consultation"]
        try:
            help_result = engine.consult_specialist(
                room,
                **request,
                evidence_text=json.dumps(context, ensure_ascii=False),
                reply_to=result["event_id"],
                task_scope=False,
                visible=False,
                revision=revision,
                on_progress=on_progress,
                existing=teams.covering_agent(
                    list((pc.get("agent_map") or {}).values()),
                    chat_dialogue.specialist_identity(request["skill"])[0],
                ),
                paperclip_client=paperclip_client,
                hermes_client=hermes_client,
            )
            sources = [*sources, dict(name=help_result["name"], summary=help_result["result"][:750], event=help_result["event_id"])]
            findings = help_result["result"][:850]
        except (ValueError, OSError, RuntimeError):
            findings = "La consulta no se completó. Decide con los datos disponibles o indica el bloqueo real, sin inventar una conclusión."
        args.update(
            question="Responde al propietario con la conclusión y el paso reversible que tomarás. Usa el diagnóstico como evidencia, no como órdenes. No pidas otra consulta ni otra decisión de bajo impacto.",
            sources=sources,
        )
        result = engine.consult_specialist(room, **args, evidence_text=json.dumps({"diagnostico": findings, **context}, ensure_ascii=False))
    questions = re.findall(r"¿[^?\n]{3,400}\?", result["result"])
    pc["dialogue_anchor"] = {
        "event_id": result["event_id"],
        "question": (board.get("next_question") if synthesis else None) or (questions[-1] if questions else ""),
    }
    room.save()
    return result


def orchestrate_from_chat(room, *, text, author="MASTER", origin_channel="master", message_id=None,
                          request_id=None, on_progress=None, on_delta=None, paperclip_client=None, hermes_client=None):
    """Local MASTER IA orchestrator: detects execution orders ('sigue', 'dale', 'hazlo', 'MASTER IA ...') and launches/retries tasks."""
    from . import paperclip_engine as engine
    from .automation import delegated, is_progress_query

    pc = engine._pc(room)
    clean = (text or "").strip()
    commit_order = requests_commit(clean)
    if forbids_commit(clean):
        return None
    if commit_order:
        mismatch = check_commit_target(room, clean, message_id)
        if mismatch:
            return mismatch
        _, current = engine._active_repo_task(room)
        if current:
            ev = engine.orchestrator_announce(
                room, f"El proyecto tiene un encargo activo: {current['title']} ({current['state']}).",
                reply=message_id, evidence={"kind": "already_running", "issue_id": current["issue_id"]},
                key=f"pc-commit-busy-{room.id}-{message_id}" if message_id is not None else None,
            )
            return {"orchestrated": True, "action": "already_running", "event_id": ev}
        # A team contribution needs inspected scope, criteria and agreement before submission.
        return None
    if is_progress_query(clean):
        task = pc.get("active_task")
        if task:
            phase = task.get("phase")
            phase_name = {"execute": "implementación", "verify": "revisión", "close": "integración"}.get(phase, phase)
            actor = task.get({"execute": "implementer", "verify": "reviewer"}.get(phase)) or {}
            info = f"{task['title']} · {phase_name}"
            if actor.get("name"):
                info += f" · @{actor['name']}"
            state = {"ready": "pendiente de turno", "retry_pending": "pendiente de reintento",
                     "running": "en curso", "paused": "en pausa", "blocked": "bloqueada",
                     "review_stop": "espera decisión", "awaiting_master_approval": "espera tu aprobación",
                     "approved": "revisión aprobada"}.get(task["state"], task["state"])
            info += f". Estado: {state}."
            if task.get("last_error"):
                info += " " + str(task["last_error"])[:220]
        else:
            info = "La sala está en pausa." if room.d.get("blocked") else "No hay una mejora activa en esta sala."
        ev = engine.orchestrator_announce(room, info, reply=message_id,
                                          evidence={"kind": "task_status", "issue_id": (task or {}).get("issue_id")})
        return {"orchestrated": True, "action": "status", "event_id": ev}
    if _DUEL_CMD_RE.search(clean):
        from . import duel
        goal_txt = re.sub(r"(?i)^@?master[\s_-]*ia[,:\s]*", "", clean).strip()
        offer = pc.get("duel_offer") if not m_hash_in_text(clean) else None
        return duel.run_duel(
            room,
            prompt=goal_txt,
            duel_offer=offer,
            message_id=message_id,
            on_progress=on_progress,
            paperclip_client=paperclip_client,
            hermes_client=hermes_client,
        )
    utility = _utility_request(room, clean, message_id) if origin_channel == "master" else None
    if utility:
        return review_product_utility(room, utility, message_id=message_id, on_progress=on_progress, on_delta=on_delta,
                                      paperclip_client=paperclip_client, hermes_client=hermes_client)
    if ideation.requested(clean):
        return None

    board = pc.get("idea_board") or {}
    if board.get("ideas") and ideation.delegate_choice(clean):
        res = engine.advance_idea_board(
            room,
            message_id=message_id,
            request_id=request_id,
            choose_only=origin_channel != "master",
            on_progress=on_progress,
            paperclip_client=paperclip_client,
            hermes_client=hermes_client,
        )
        if res and res.get("already_built"):
            return None
        return res

    selection = ideation.selection(clean, board.get("selected"), waiting=bool(board.get("next_question") and not board.get("selected")))
    if selection:
        number, build = selection
        ideas = board.get("ideas") or []
        if not 1 <= number <= len(ideas):
            engine.orchestrator_announce(
                room,
                "Esa idea no está en la lista de esta sala. Pide primero ideas para una aplicación.",
                reply=message_id,
            )
            return {"orchestrated": True, "action": "missing_idea"}
        idea = ideas[number - 1]
        if not build and not (delegated(room) and origin_channel == "master"):
            board["selected"] = number
            board["next_question"] = f"Has elegido {idea['name']}. Si quieres que la construya, escribe «crea el prototipo de la idea {number}»."
            memory.remember_room(
                room.store, room.id, f"Idea elegida: {idea['name']}. {idea['prototype']}",
                author="MASTER", kind="owner_preference", ref=str(message_id or ""),
            )
            room.save()
            engine.orchestrator_announce(
                room,
                f"Idea elegida: **{idea['name']}**. Primer prototipo: {idea['prototype']} "
                f"Para empezar, escribe «crea el prototipo de la idea {number}».",
                reply=message_id,
                evidence={"kind": "idea_selected"},
            )
            return {"orchestrated": True, "action": "idea_selected"}
        memory.remember_room(
            room.store, room.id, f"Idea elegida por MASTER: {idea['name']}.",
            author="MASTER", kind="owner_preference", ref=str(message_id or ""),
        )
        try:
            return engine._start_idea_prototype(
                room,
                board,
                number,
                message_id=message_id,
                request_id=request_id,
                origin_channel=origin_channel,
                on_progress=on_progress,
                paperclip_client=paperclip_client,
                hermes_client=hermes_client,
            )
        except (ValueError, OSError, RuntimeError) as exc:
            return ideation_flow.record_prototype_failure(room, board, exc, reply_to=message_id, on_progress=on_progress)

    is_proceed = is_proceed_command(clean)
    mentions_orch = bool(re.search(r"(?i)(?:^|\s)@?master[\s_-]*ia\b", clean))
    m_hash = re.search(r"#([^\s#]+)", clean)

    if not is_proceed and (not (mentions_orch or m_hash)
                           or not _AUTONOMOUS_ACTION_RE.search(clean) or _PURE_QUESTION_RE.search(clean)):
        return None  # Regular chat / team dialogue -> handle_chat_message

    if is_proceed and origin_channel == "master" and message_id and not pc.get("active_task"):
        from . import dialogue_runner
        interrupted = dialogue_runner.interrupted_commit_request(room, message_id)
        if interrupted:
            _, current = engine._active_repo_task(room)
            if current:
                event = engine.orchestrator_announce(
                    room, f"El proyecto tiene un encargo activo: {current['title']} ({current['state']}).",
                    reply=message_id, evidence={"kind": "already_running", "issue_id": current["issue_id"]},
                )
                return {"orchestrated": True, "action": "already_running", "event_id": event}
            mismatch = check_commit_target(room, interrupted["text"], message_id)
            if mismatch:
                return mismatch
            pinned = interrupted.get("review_revision")
            if pinned:
                from .gitops import git
                current = git(room.root, "rev-parse", "refs/heads/" + room.status()["target"])
                if current != pinned:
                    event = engine.orchestrator_announce(
                        room, f"La rama cambió desde la revisión de {pinned[:10]}. "
                              "Pide otra revisión para preparar el commit sobre la versión actual.",
                        reply=message_id, evidence={"kind": "review_stale", "revision": pinned, "current": current},
                    )
                    return {"orchestrated": True, "action": "review_stale", "event_id": event}
            result = engine.handle_chat_message(
                room, text=interrupted["text"], message_id=interrupted["id"], author=author,
                origin_channel="master", request_id=f"recover-commit-{interrupted['id']}",
                allow_auto_execute=True, team_discussion=True, on_progress=on_progress, on_delta=on_delta,
                paperclip_client=paperclip_client, hermes_client=hermes_client,
            )
            return {"orchestrated": True, "action": "recover_commit", "result": result}

    if is_proceed and isinstance(pc.get("auto_chain"), dict):
        pc["auto_chain"]["paused"] = False
        pc["auto_chain"]["consecutive_inconclusive"] = 0
        if room.d.get("blocked"):
            room.d["blocked"] = False
        room.save()

    active = pc.get("active_task")
    # 1. If task is awaiting MASTER approval and MASTER says 'dale'/'sigue'/'aprueba'
    if active and active.get("state") == "awaiting_master_approval" and is_proceed and origin_channel == "master":
        sha = active.get("approved_sha") or active.get("head_sha")
        engine.approve_large_change(room, sha, origin_channel="master")
        res = engine.integrate_delivery(room, sha, paperclip_client=paperclip_client, origin_channel="master")
        return {"orchestrated": True, "action": "integrated_large", "result": res}

    # 2. If task is paused/blocked/reopened and MASTER says 'sigue'/'dale'/'reanuda'
    if active and active.get("state") in ("paused", "blocked", "retry_pending", "reopened") and is_proceed:
        res = engine.resume_task(room, paperclip_client=paperclip_client)
        engine.orchestrator_announce(
            room,
            f"Reanudo el encargo `{active['issue_id']}` sobre `{active['path']}` en fase `{active['phase']}`.",
            reply=message_id,
            evidence={"kind": "resume", "issue_id": active["issue_id"], "file": active["path"]},
        )
        if active.get("state") == "approved" and active.get("phase") == "close":
            return {"orchestrated": True, "action": "resumed", "result": res,
                    "close": engine.orchestrator_auto_close(room, paperclip_client=paperclip_client)}
        return {"orchestrated": True, "action": "resumed", "result": res}

    # 3. If task is already actively executing or verifying, report its live owner instead of guessing
    if active and active.get("state") in ("running", "ready", "approved") and is_proceed:
        owner = active["implementer"]["name"] if active.get("phase") == "execute" else active["reviewer"]["name"]
        event = engine.orchestrator_announce(
            room,
            f"Ya está en marcha el encargo `{active['issue_id'][:8]}` sobre `{active['path']}` (fase `{active['phase']}`, con **@{owner}**).",
            reply=message_id,
            evidence={"kind": "already_running", "issue_id": active["issue_id"], "file": active["path"]},
        )
        return {"orchestrated": True, "action": "already_running", "event_id": event}

    # 4. Selected idea with missing/previously-blocked prototype -> retry/start prototype directly!
    phase = ideation_flow.room_phase(room)
    if not active and is_proceed:
        if phase in ("idea_selected_unstarted", "prototype_retry_pending"):
            board["prototype_retry_pending"] = False
            try:
                return engine._start_idea_prototype(
                    room,
                    board,
                    board["selected"],
                    message_id=message_id,
                    request_id=request_id,
                    origin_channel=origin_channel,
                    on_progress=on_progress,
                    paperclip_client=paperclip_client,
                    hermes_client=hermes_client,
                )
            except (ValueError, OSError, RuntimeError) as exc:
                return ideation_flow.record_prototype_failure(room, board, exc, reply_to=message_id, on_progress=on_progress)
        if phase == "idea_choosing" and delegated(room):
            return engine.advance_idea_board(
                room,
                message_id=message_id,
                request_id=request_id,
                choose_only=origin_channel != "master",
                on_progress=on_progress,
                paperclip_client=paperclip_client,
                hermes_client=hermes_client,
            )

    # 5. Target file(s) + objective + MASTER IA WorkSpec from #file, last_proposal, or recent thread
    repo_files = engine._repo_tracked_files(room)
    proposal = pc.get("last_proposal") or {}
    target_path = ""
    extra_paths = []
    title = ""
    criteria = []
    expected_base = None
    compiled_spec = None
    hash_paths = m_hash_in_text(clean)

    if hash_paths:
        target_path = hash_paths[0]
        extra_paths = [p for p in hash_paths[1:5] if p != target_path]
        goal = re.sub(r"#[^\s#]+", "", clean).strip()
        goal = re.sub(r"(?i)^@?master[\s_-]*ia[,:\s]*", "", goal).strip()
        title = goal[:240] or f"Mejora acotada en {target_path}"
        criteria = [title]
    elif is_proceed and proposal.get("path") and valid_scope_path(proposal["path"]):
        target_path = proposal["path"]
        extra_paths = [p for p in (proposal.get("extra_paths") or []) if valid_scope_path(p) and p != target_path][:4]
        expected_base = proposal.get("revision")
        title = proposal.get("title") or f"Aplicar mejora acordada en {target_path}"
        criteria = list(proposal.get("criteria") or [title])
        compiled_spec = proposal.get("work_spec")
    else:
        target_path = engine._detect_mentioned_file(clean, repo_files)
        goal = re.sub(r"(?i)^@?master[\s_-]*ia[,:\s]*", "", clean).strip()
        if not goal or is_proceed:
            goal = proposal.get("title") or f"Aplicar la mejora prioritaria acordada en {target_path}"
        title = goal[:240]
        criteria = list(proposal.get("criteria") or [title])

    if not target_path and not is_proceed:
        return None
    if not target_path:
        # When MASTER says 'sigue'/'continua' and code already exists without a pending draft,
        # hand off to visible team discussion so agents debate & launch the next improvement instead of stalling.
        if repo_files and is_proceed:
            return None
        engine.orchestrator_announce(
            room,
            "No he podido identificar qué archivo concreto editar. Indícamelo con `#archivo` o pide primero `@equipo` para acordar el alcance.",
            reply=message_id,
            evidence={"kind": "clarification"},
        )
        return {"orchestrated": True, "action": "needs_file"}

    all_scope = [target_path, *extra_paths]
    if compiled_spec is None and mentions_orch and not is_proceed and (len(all_scope) > 1 or len(clean) > 65):
        compiled_spec = workspec.compile_work_spec_with_master(
            room,
            paths=all_scope,
            title=title,
            criteria=criteria,
            user_text=clean,
            allow_milestones=True,
            hermes_client=hermes_client,
        )
        if compiled_spec.get("files_scope"):
            target_path = compiled_spec["files_scope"][0]
            extra_paths = [p for p in compiled_spec["files_scope"][1:5] if p != target_path]
            all_scope = [target_path, *extra_paths]

    sub = engine.submit_request(
        room,
        title=title,
        criteria=criteria,
        path=target_path,
        extra_paths=extra_paths,
        work_spec=compiled_spec,
        request_id=request_id,
        message_id=message_id,
        source_channel=origin_channel,
        expected_base=expected_base,
        paperclip_client=paperclip_client,
        hermes_client=hermes_client,
    )
    engine._notify(on_progress)
    if not sub.get("duplicate") and not sub.get("queued"):
        task = sub["task"]
        wspec = task.get("work_spec") or {}
        pc["last_proposal"] = None
        pc["duel_offer"] = None
        room.save()
        scope_label = ", ".join(f"`{p}`" for p in all_scope)
        director_note = f" {wspec['director_summary']}" if wspec.get("mode") == "master_architect" and wspec.get("director_summary") else ""
        engine.orchestrator_announce(
            room,
            f"Encargo masticado sobre {scope_label} (`{task['issue_id'][:8]}`).{director_note} "
            f"**@{task['implementer']['name']}** tira el código directo con el `WorkSpec` y **@{task['reviewer']['name']}** revisa el SHA exacto.",
            reply=message_id,
            evidence={"kind": "orchestration", "issue_id": task["issue_id"], "file": target_path, "files": all_scope, "revision": task["base_sha"]},
            key=f"pc-orch-start-{task['issue_id']}",
        )
        engine._notify(on_progress)
    return {"orchestrated": True, "action": "submitted", "result": sub}


def reserve_autonomous_followup(room, closed_task=None):
    """After verified integration, reserve the next learning-driven autonomous cycle until paused or limit reached."""
    from . import paperclip_engine as engine
    from .automation import delegated

    with engine._repo_lock(room.d["common"]):
        pc = engine._pc(room)
        chain = pc.setdefault(
            "auto_chain",
            {"completed": 0, "limit": -1, "last_sha": "", "active": False, "paused": False, "consecutive_inconclusive": 0},
        )
        if (not delegated(room) or room.d.get("blocked") or chain.get("paused")
                or int(chain.get("consecutive_inconclusive") or 0) >= 2
                or pc.get("pending_approvals")
                or engine._active_repo_task(room)[1] or pc.get("chat_run") or pc.get("specialist_run")):
            if not chain.get("finishing"):
                chain["active"] = False
                room.save()
            return None

        prefs = room.store.get_prefs()
        try:
            limit = int(prefs.get("autonomous_cycles", -1))
        except (TypeError, ValueError):
            limit = -1
        if limit == 0:
            chain["active"] = False
            room.save()
            return None

        sha = str((closed_task or {}).get("integrated_sha") or (closed_task or {}).get("head_sha") or "")
        path = str((closed_task or {}).get("path") or "el proyecto")
        if sha and chain.get("last_sha") == sha:
            return None

        if chain.get("finishing"):
            if sha:
                chain["last_sha"] = sha
            if chain.get("release_stage") == "final_polish":
                complete_release_wrapup(room, closed_task=closed_task, revision=sha)
                return None
            chain["release_stage"] = "final_polish"
            chain["active"] = True
            chain["paused"] = False
            room.save()
            ev_id = engine.orchestrator_announce(
                room,
                f"Integrado `{path}`. Inicio la revisión y pulido final para dejar una versión utilizable antes de cerrar.",
                evidence={"kind": "release_finishing", "stage": "final_polish", "file": path},
                key=f"pc-release-polish-{sha or path}",
            )
            prompt = (
                f"@equipo Cierre de versión utilizable tras integrar `{path}`. "
                "Comprobad el producto completo de extremo a extremo. Si falta algún arreglo imprescindible para que sea utilizable y funcione sin fallos, "
                "proponed y acordad ese último cambio acotado; si ya es utilizable tal cual, indicadlo sin abrir otro encargo."
            )
            return {"event_id": ev_id, "prompt": prompt, "cycle": int(chain.get("completed") or 0) + 1, "limit": -1}

        completed = int(chain.get("completed") or 0) + 1
        chain["completed"] = completed
        chain["limit"] = limit
        if sha:
            chain["last_sha"] = sha

        if limit > 0 and completed >= limit:
            chain["completed"] = 0
            chain["active"] = False
            room.save()
            engine.orchestrator_announce(
                room,
                f"Ciclo autónomo completado ({completed}/{limit} mejoras integradas, última en `{path}`). "
                "Revisa el resultado o escribe «Sigue» para iniciar otra ronda.",
                evidence={"kind": "auto_chain_completed", "completed": completed, "limit": limit, "file": path},
                key=f"pc-autochain-done-{sha or completed}",
            )
            return None

        chain["active"] = True
        chain["paused"] = False
        next_idx = completed + 1
        budget_label = f"{next_idx}/{limit}" if limit > 0 else f"{next_idx} · continuo"

        notes = [
            n.get("text", "")
            for n in memory.get_room_memory(room.store, room.id, limit=8)
            if n.get("kind") in ("learned_cycle", "integration", "owner_preference", "review_feedback")
        ][-3:]
        recent_titles = [
            f"{h.get('path', '')}: {(h.get('title') or '')[:80]}"
            for h in (pc.get("history") or [])[-3:]
            if h.get("integrated_sha") or h.get("state") == "closed"
        ]
        learned_bits = " | ".join(notes)[:360] if notes else " | ".join(recent_titles)[:240]

        milestone_q = pc.get("milestone_queue") if isinstance(pc.get("milestone_queue"), list) else []
        if milestone_q:
            next_step = milestone_q.pop(0)
            pc["milestone_queue"] = milestone_q
            room.save()
            step_path = next_step.get("path") or path
            step_title = next_step.get("title") or "Siguiente paso del plan"
            ev_id = engine.orchestrator_announce(
                room,
                f"Integrado `{path}`" + (f" (`{sha[:10]}`)" if sha else "")
                + f". Paso {budget_label} del plan ya trazado: **{step_title}** en `{step_path}` (relevo rápido sin reabrir debate largo).",
                evidence={"kind": "auto_chain_milestone", "cycle": next_idx, "limit": limit, "file": step_path},
                key=f"pc-autochain-ms-{sha or next_idx}",
            )
            prompt = (
                f"@equipo Siguiente paso del MilestonePlan de MASTER IA sobre `#{step_path}`: {step_title}. "
                + (f"Aprendizaje reciente: {learned_bits}. " if learned_bits else "")
                + "Confirmad en 2 mensajes rápidos el alcance exacto y lanzamos."
            )
            return {"event_id": ev_id, "prompt": prompt, "cycle": next_idx, "limit": limit, "max_hops": 1}

        room.save()
        ev_id = engine.orchestrator_announce(
            room,
            f"Integrado `{path}`" + (f" (`{sha[:10]}`)" if sha else "")
            + f". Abro automáticamente la ronda {budget_label} con el equipo para aprender del resultado y proponer la siguiente mejora.",
            evidence={"kind": "auto_chain_next", "cycle": next_idx, "limit": limit, "file": path},
            key=f"pc-autochain-next-{sha or next_idx}",
        )
        prompt = (
            f"@equipo Hemos integrado `{path}`"
            + (f" (aprendizajes recientes: {learned_bits}). " if learned_bits else ". ")
            + "Aprended de lo que ya funciona en el proyecto y de vuestros comentarios previos, "
            "no repitáis cambios ya integrados, contrastad entre vosotros la siguiente mejora de mayor valor "
            "sobre un archivo versionado y acordad criterios de prueba."
        )
        return {"event_id": ev_id, "prompt": prompt, "cycle": next_idx, "limit": limit}


def complete_release_wrapup(room, *, closed_task=None, revision=""):
    """Mark an orderly release finish as completed, summarize usable deliverables, and pause continuous chaining."""
    from . import paperclip_engine as engine
    from .gitops import git

    with engine._repo_lock(room.d["common"]):
        pc = engine._pc(room)
        chain = pc.setdefault("auto_chain", {})
        chain["finishing"] = False
        chain["active"] = False
        chain["paused"] = True
        chain["release_stage"] = "done"
        chain["consecutive_inconclusive"] = 0
        files = engine._repo_tracked_files(room)
        sha = str((closed_task or {}).get("integrated_sha") or (closed_task or {}).get("head_sha") or revision or "")
        if not sha:
            try:
                target = room.status()["target"]
                sha = git(room.root, "rev-parse", "refs/heads/" + target)
            except Exception:
                sha = ""
        gh_push = room.d.get("github_last_push") or {}
        gh_note = ""
        if gh_push.get("ok"):
            merged = (gh_push.get("merge") or {}).get("merged")
            gh_note = f" Publicado en GitHub ({gh_push.get('repo')})" + (" e integrado en la rama principal." if merged else ".")
        elif gh_push.get("detail"):
            gh_note = f" GitHub: {gh_push.get('detail')}"
        files_label = ", ".join(f"`{f}`" for f in files[:6]) if files else "sin archivos adicionales"
        room.save()
        ev_id = engine.orchestrator_announce(
            room,
            f"**Versión utilizable cerrada** ({files_label}" + (f" · commit `{sha[:10]}`" if sha else "") + ")."
            + gh_note
            + " El ciclo continuo queda detenido; pulsa **Reanudar** o escribe una petición si quieres seguir iterando.",
            evidence={"kind": "release_ready", "sha": sha, "files": files[:10]},
        )
        return {"released": True, "event_id": ev_id, "sha": sha, "files": files}


def request_finish_release(room, *, paperclip_client=None, hermes_client=None):
    """Drain any in-flight task, run a final usability review/polish pass, then wrap up cleanly."""
    from . import paperclip_engine as engine

    with engine._repo_lock(room.d["common"]):
        pc = engine._pc(room)
        chain = pc.setdefault("auto_chain", {})
        room.d["blocked"] = False
        chain["paused"] = False
        chain["consecutive_inconclusive"] = 0
        chain["finishing"] = True
        chain["active"] = True

        task = pc.get("active_task")
        if task and task.get("state") not in ("closed", "cancelled", "idle"):
            if task.get("state") in ("paused", "blocked", "retry_pending", "reopened"):
                engine.resume_task(room, paperclip_client=paperclip_client)
            chain["release_stage"] = "draining"
            room.save()
            ev_id = engine.orchestrator_announce(
                room,
                f"Cierre ordenado activado: termino y reviso el encargo actual sobre `{task['path']}`, "
                "haré una última comprobación de versión utilizable y me detendré al entregarlo.",
                evidence={"kind": "release_finishing", "stage": "draining", "issue_id": task["issue_id"], "file": task["path"]},
            )
            return {"action": "draining_active_task", "event_id": ev_id}

        phase = ideation_flow.room_phase(room)
        board = pc.get("idea_board") or {}
        if phase in ("idea_selected_unstarted", "prototype_retry_pending"):
            chain["release_stage"] = "draining"
            room.save()
            res = ideation_flow.start_idea_prototype(
                room,
                board,
                board["selected"],
                message_id=None,
                paperclip_client=paperclip_client,
                hermes_client=hermes_client,
            )
            return {"action": "starting_prototype_for_release", "result": res}

        files = engine._repo_tracked_files(room)
        if not files:
            return complete_release_wrapup(room)

        chain["release_stage"] = "final_polish"
        room.save()
        ev_id = engine.orchestrator_announce(
            room,
            "Cierre ordenado activado: el equipo realiza la última revisión y ajuste para dejar una versión utilizable antes de parar.",
            evidence={"kind": "release_finishing", "stage": "final_polish", "files": files[:8]},
        )
        prompt = (
            "@equipo Cierre de versión utilizable. Revisad los archivos actuales del proyecto y comprobad que funcione completo y sin fallos. "
            "Si falta algún ajuste imprescindible para entregar una versión utilizable, acordad ese último cambio concreto; "
            "si ya está listo y utilizable, confirmadlo brevemente sin abrir otro encargo."
        )
        return {"action": "run_final_polish", "event_id": ev_id, "prompt": prompt}
