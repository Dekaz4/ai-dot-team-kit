"""MASTER IA local orchestrator: unified intent routing, direct execution & autonomous cycle chaining."""
import json
import re
import subprocess
import time

from dotkit.validators import valid_scope_path
from . import chat_dialogue, ideation, ideation_flow, memory, teams, workspec
from .store import check

ORCHESTRATOR_NAME = "MASTER IA"

_PROCEED_RE = re.compile(
    r"^(?:@?(?:master[\s_-]*ia|dekaz|equipo)[,:\s]+)?(?:"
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
_DUEL_CMD_RE = re.compile(
    r"(?i)\b(?:duelo(?:\s+a/?b)?|compara(?:d|r)?\s+(?:2|dos)\s+(?:enfoques|propuestas|opciones)|"
    r"que\s+cada\s+uno\s+(?:construya|haga|implemente)\s+su\s+(?:propuesta|enfoque|versi[oó]n)|"
    r"lanza(?:r)?\s+(?:el\s+)?duelo)\b"
)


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
    command = re.sub(r",\s*¿?no\?+[.!]*$", "", (text or "").strip(), flags=re.I)
    return bool(_PROCEED_RE.fullmatch(command))


def team_order(text):
    """Distinguish a request to choose work from approval or a generic continuation."""
    if "?" in (text or "") or "¿" in (text or ""):
        return ""
    line = " ".join(ideation._plain(text or "").strip(" .!").split())
    line = re.sub(r"^@?(?:master[ _-]*ia|dekaz|equipo)[,: ]+", "", line)
    line = re.sub(r"^(?:pues|entonces|por favor)[, ]+", "", line)
    if re.fullmatch(r"(?:que lo haga(?:n| el equipo)?|que el equipo lo haga|hacedlo|haganlo)", line):
        return "follow"
    if re.fullmatch(
        r"(?:(?:sigue|seguid|sigan|continua|continuad|continuen) mejorando|mejorad|mejoren|mejoralo|mejoradlo)"
        r"(?: todo| esto| todo esto| el codigo| (?:todo )?(?:el|este) (?:proyecto|repo|repositorio))?"
        r"|mejora (?:todo|esto|todo esto|todo el proyecto|este proyecto|el proyecto)"
        r"|que (?:decida|elija) el equipo|que el equipo (?:decida|elija)"
        r"|(?:decidid|elegid)(?: vosotros)?|(?:decidan|elijan) ustedes", line
    ):
        return "choose"
    return ""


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
    if team_order(clean) or is_proceed_command(clean) or requests_commit(clean) or _DUEL_CMD_RE.search(clean):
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
    shared = memory.build_context_bundle(room.store, room.id, None, room_limit=30)["room_memory"]
    notes = [n["text"] for n in shared if n.get("kind") == "owner_preference"]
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

    def dispatch_context(**extra):
        # Consent may narrow between the first specialist consultation and the answer.
        payload = {**context, **extra}
        if not memory.provider_scope_allows(room, "messages"):
            for key in ("recent", "replied_message", "pending_question", "next_step", "current_ideas", "selected_idea"):
                payload.pop(key, None)
        if not memory.provider_scope_allows(room, "memory"):
            payload.pop("owner_preferences", None)
        return json.dumps(payload, ensure_ascii=False)

    requested_role = teams.requested_reserve(text, config["brief"]) if not synthesis else None
    if requested_role:
        try:
            support = engine.consult_specialist(
                room,
                skill=requested_role["skill"],
                reason="Consulta dirigida por el propietario al perfil del proyecto.",
                question=("Responde a la pregunta del propietario desde tu especialidad. " + requested_role["responsibility"]),
                deliverable=requested_role["deliverable"],
                evidence_text=dispatch_context(),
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
        existing={"name": ORCHESTRATOR_NAME},
        on_progress=on_progress,
        on_delta=on_delta,
        paperclip_client=paperclip_client,
        hermes_client=hermes_client,
    )
    result = engine.consult_specialist(
        room, **args, evidence_text=dispatch_context(), allow_consultation=allow_consult
    )
    if result.get("consultation"):
        request = result["consultation"]
        try:
            help_result = engine.consult_specialist(
                room,
                **request,
                evidence_text=dispatch_context(),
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
        result = engine.consult_specialist(room, **args, evidence_text=dispatch_context(diagnostico=findings))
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
    order = team_order(clean)
    if order:
        proposal = pc.get("last_proposal") or {}
        if (room.d.get("blocked") or pc.get("active_task") or pc.get("pending_approvals")
                or proposal.get("important") or pc.get("chat_run")
                or release_status(room).get("state") in ("incomplete", "final_polish", "draining", "blocked")):
            return orchestrate_from_chat(room, text="estado", message_id=message_id, origin_channel=origin_channel)
        _, other = engine._active_repo_task(room)
        if other:
            event = engine.orchestrator_announce(
                room, "Hay un encargo activo en otra sala de este repositorio.",
                reply=message_id, evidence={"kind": "already_running", "issue_id": other["issue_id"]})
            return {"orchestrated": True, "action": "already_running", "event_id": event}
        # A previous conversational answer cannot supply approval, a path or a Git revision.
        if (order == "follow" and proposal.get("revision") and proposal.get("path")
                and origin_channel == "master" and delegated(room)):
            clean = "sigue"
        else:
            return None  # The dialogue runner gathers evidence and asks an independent reviewer.
    if is_progress_query(clean):
        task = pc.get("active_task")
        if task:
            info = _task_state(task)
        else:
            info = _idle_status(room, pc)
        ev = engine.orchestrator_announce(room, info, reply=message_id,
                                          evidence={"kind": "task_status", "issue_id": (task or {}).get("issue_id")},
                                          key=f"pc-status-{room.id}-{message_id}" if message_id is not None else None)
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
    active = pc.get("active_task")
    if is_proceed and not active:
        release = release_status(room)
        if release.get("state") in ("incomplete", "final_polish", "draining", "blocked"):
            if (origin_channel == "master" and release["state"] == "incomplete"
                    and not pc.get("chat_run") and not room.d.get("blocked")):
                from .dialogue_runner import chat_request_key
                reservation = request_finish_release(
                    room, paperclip_client=paperclip_client, hermes_client=hermes_client,
                    resume_key=chat_request_key(room, message_id, request_id),
                )
                result = reservation
                if reservation["action"] == "run_final_polish":
                    event_id = reservation["event_id"]
                    result = engine.handle_chat_message(
                        room, text=reservation["prompt"], message_id=event_id, author=ORCHESTRATOR_NAME,
                        origin_channel="master", request_id=f"finish-release-{event_id}",
                        allow_auto_execute=True, team_discussion=True, on_progress=on_progress, on_delta=on_delta,
                        paperclip_client=paperclip_client, hermes_client=hermes_client,
                    )
                return {"orchestrated": True, "action": "resume_release", "result": result}
            return _report_continuity(room, pc, message_id)
    if is_proceed and not order and origin_channel == "master" and message_id is not None and not active:
        from . import dialogue_runner
        if not dialogue_runner.pending_review(room):
            previous = dialogue_runner.interrupted_team_order(room, message_id)
            if previous and not engine._active_repo_task(room)[1]:
                result = engine.handle_chat_message(
                    room, text=previous["text"], message_id=previous["id"], author="MASTER",
                    origin_channel="master", request_id=f"recover-team-{previous['failure']}",
                    expected_revision=previous["revision"], allow_auto_execute=delegated(room),
                    team_discussion=True, on_progress=on_progress, on_delta=on_delta,
                    paperclip_client=paperclip_client, hermes_client=hermes_client,
                )
                return {"orchestrated": True, "action": "recover_team_review", "result": result}
            original = dialogue_runner.interrupted_commit_request(room, message_id)
            if original and not engine._active_repo_task(room)[1]:
                result = engine.handle_chat_message(
                    room, text=original["text"], message_id=original["id"], author="MASTER",
                    origin_channel="master", request_id=f"recover-commit-{original['id']}",
                    allow_auto_execute=True, team_discussion=True, on_progress=on_progress, on_delta=on_delta,
                    paperclip_client=paperclip_client, hermes_client=hermes_client,
                )
                return {"orchestrated": True, "action": "recover_commit", "result": result}
    mentions_orch = bool(re.search(r"(?i)(?:^|\s)@?master[\s_-]*ia\b", clean))
    m_hash = re.search(r"#([^\s#]+)", clean)
    approval = re.fullmatch(r"(?i)(?:@?master[\s_-]*ia[,\s]+)?apruebo (?:el )?cambio(?: grande)?\s+([0-9a-f]{7,64})[.!]?", clean)
    if active and active.get("state") == "awaiting_master_approval" and (is_proceed or approval):
        sha = active.get("approved_sha") or active.get("head_sha")
        if origin_channel == "master" and approval and sha and sha.startswith(approval[1].lower()):
            engine.approve_large_change(room, sha, origin_channel="master")
            res = engine.integrate_delivery(room, sha, paperclip_client=paperclip_client, origin_channel="master")
            return {"orchestrated": True, "action": "integrated_large", "result": res}
        engine.orchestrator_announce(
            room, f"El cambio grande espera la decisión de MASTER sobre `{sha[:10]}`. "
                  f"Puedes revisarlo y pulsar «Aprobar cambio grande» o escribir «apruebo el cambio {sha[:10]}».",
            reply=message_id, evidence={"kind": "approval_required", "sha": sha},
            key=f"pc-approval-instructions-{sha}",
        )
        return {"orchestrated": True, "action": "approval_required"}

    if not is_proceed and (not (mentions_orch or m_hash)
                           or not _AUTONOMOUS_ACTION_RE.search(clean) or _PURE_QUESTION_RE.search(clean)):
        return None  # Regular chat / team dialogue -> handle_chat_message

    if is_proceed and active and active.get("state") not in (
            "running", "ready", "approved", "paused", "blocked", "retry_pending", "reopened"):
        return orchestrate_from_chat(room, text="estado", message_id=message_id, origin_channel=origin_channel)
    if is_proceed and not active and not pc.get("last_proposal") and not board.get("ideas"):
        return _report_continuity(room, pc, message_id)

    if is_proceed and isinstance(pc.get("auto_chain"), dict):
        pc["auto_chain"]["paused"] = False
        pc["auto_chain"]["consecutive_inconclusive"] = 0
        if room.d.get("blocked"):
            room.d["blocked"] = False
        room.save()

    # 2. If task is paused/blocked/reopened and MASTER says 'sigue'/'dale'/'reanuda'
    if active and active.get("state") in ("paused", "blocked", "retry_pending", "reopened") and is_proceed:
        res = engine.resume_task(room, paperclip_client=paperclip_client)
        if res.get("resumed") is False:
            engine.orchestrator_announce(
                room, res.get("error") or "El encargo sigue detenido. Consulta el último intento para elegir otra estrategia.",
                reply=message_id, evidence={"kind": "resume_blocked", "issue_id": active["issue_id"]},
                key=f"pc-resume-blocked-{active['issue_id']}-{active.get('head_sha', '')}-{res.get('reason', '')}",
            )
            return {"orchestrated": True, "action": "resume_blocked", "result": res}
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
        step = {"ready": f"Espera el turno de @{owner}.", "running": f"Está trabajando @{owner}.",
                "approved": "La revisión está aprobada. Falta comprobar la integración."}[active["state"]]
        event = engine.orchestrator_announce(
            room,
            f"Encargo `{active['issue_id'][:8]}` sobre `{active['path']}`. {step}",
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
        return _report_continuity(room, pc, message_id)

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
        create_path=chat_dialogue.is_creation_request(clean) and any(p not in repo_files for p in all_scope),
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
            f"Encargo preparado sobre {scope_label} (`{task['issue_id'][:8]}`).{director_note} "
            f"El siguiente turno es de **@{task['implementer']['name']}**. Cuando entregue el cambio, "
            f"**@{task['reviewer']['name']}** comprobará esa revisión.",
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
        if ((not delegated(room) and not chain.get("finishing")) or room.d.get("blocked") or chain.get("paused")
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
        if limit == 0 and not chain.get("finishing"):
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
            polish = _reserve_release_review(room, pc, expected=sha)
            if polish["action"] != "run_final_polish":
                return None
            return {**polish, "cycle": int(chain.get("completed") or 0) + 1, "limit": -1}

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

        from . import studio_handoff
        if (not pc.get("milestone_queue") and studio_handoff.continuing_product(room)
                and studio_handoff.can_start(room)):
            room.save()
            event = engine.orchestrator_announce(
                room, f"Documentación integrada en `{sha[:10]}`. Aún falta la aplicación. "
                      "El siguiente paso es definir un flujo que puedas probar y crear los primeros archivos de código.",
                evidence={"kind": "studio_first_product", "cycle": next_idx, "revision": sha},
                key=f"pc-autochain-product-{sha}",
            )
            return {"event_id": event, "first_product": True, "cycle": next_idx, "limit": limit}

        notes = [
            n.get("text", "")
            for n in memory.build_context_bundle(room.store, room.id, None, room_limit=8)["room_memory"]
            if n.get("kind") in ("learned_cycle", "integration", "owner_preference", "review_feedback")
        ][-3:]
        recent_titles = [
            f"{h.get('path', '')}: {(h.get('title') or '')[:80]}"
            for h in (pc.get("history") or [])[-3:]
            if h.get("integrated_sha") or h.get("state") == "closed"
        ]
        learned_bits = ""
        if memory.provider_scope_allows(room, "memory"):
            learned_bits = " | ".join(notes)[:360]
            if not learned_bits and memory.provider_scope_allows(room, "messages"):
                learned_bits = " | ".join(recent_titles)[:240]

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


def release_status(room):
    """Read-only projection, including old rooms left finishing without a reserved turn."""
    pc = room.d.get("paperclip") or {}
    chain = pc.get("auto_chain") or {}
    release = dict(chain.get("release") or {})
    if not chain.get("finishing"):
        return release if release.get("state") in {"blocked", "incomplete", "done"} else {}
    task = pc.get("active_task")
    review = pc.get("pending_review") or {}
    if task:
        release.update(state="draining", detail=f"El cierre espera el encargo {task.get('issue_id', '')}.")
    elif pc.get("chat_run") or (review.get("release_id") and review.get("state") in ("ready", "rate_limited", "uncertain")):
        owner = (pc.get("chat_run") or review).get("agent") or ORCHESTRATOR_NAME
        detail = {"rate_limited": "El proveedor ha pedido esperar antes de continuar.",
                  "uncertain": "Falta confirmar el último envío. No lo repetiré."}.get(review.get("state"))
        release.update(state="final_polish", owner=owner, detail=detail or f"Revisión final pendiente de {owner}.")
    elif (not release or release.get("state") == "draining" or
          (review.get("release_id") == release.get("event_id") and review.get("state") in ("incomplete", "stale")) or
          (not pc.get("service_chat_queue") and time.time() - release.get("reserved_at", 0) > 120)):
        release.update(state="incomplete", detail="La revisión final se interrumpió. Escribe «sigue» para retomarla.")
    return release


def _task_state(task):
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
    return info


def grounded_answer(room, text):
    """Source operational announcements from the ledger, never from a read-only chat reply."""
    statement = ideation._plain(text).replace("*", "").replace("\x60", "")
    if not re.search(
        r"\b(?:equipo en marcha|(?:el )?equipo (?:ya )?esta trabajando|"
        r"ya (?:estan|estamos) trabajando|(?:he|hemos) (?:asignado|iniciado|lanzado|integrado)|"
        r"(?:tiene|tenemos|recibio) (?:ya )?el visto bueno|"
        r"esta aprobad[oa] por|ha (?:aprobado|dado el visto bueno)|"
        r"list[oa] para integrar|el equipo decide)\b", statement
    ):
        return text
    pc = room.d.get("paperclip") or {}
    task = pc.get("active_task")
    if not task:
        return _idle_status(room, pc)
    return _task_state(task)


def _idle_status(room, pc):
    if room.d.get("blocked"):
        return "La sala está en pausa."
    if pc.get("pending_approvals"):
        return "Hay aprobaciones pendientes. Revisa las solicitudes antes de iniciar otro encargo."
    release = release_status(room)
    if release.get("detail") and release["state"] != "done":
        return release["detail"]
    if pc.get("chat_run"):
        return f"Hay un turno de {pc['chat_run'].get('agent') or 'conversación'} pendiente de respuesta."
    review = pc.get("pending_review") or {}
    if review.get("state") in ("ready", "uncertain", "rate_limited", "incomplete", "stale"):
        return {"ready": "Hay una revisión pendiente. Escribe «sigue» para continuar.",
                "uncertain": "Falta confirmar el último envío al proveedor.",
                "rate_limited": "La revisión espera a que el proveedor admita otra consulta.",
                "incomplete": "La revisión anterior quedó incompleta. Repite el encargo para iniciar otra.",
                "stale": "La versión o la conexión cambió. Hace falta otra revisión."}[review["state"]]
    if pc.get("last_proposal"):
        prefix = ("La propuesta requiere tu decisión. " if pc["last_proposal"].get("important")
                  else "Propuesta pendiente. ")
        return prefix + str(pc["last_proposal"].get("title") or "")[:240]
    chain = pc.get("auto_chain") or {}
    if chain.get("paused") and chain.get("release_stage") == "done":
        return "La versión anterior se cerró. No hay un encargo activo. Escribe «Seguid mejorando esto» para iniciar otra revisión."
    project = room.d.get("studio_project") or {}
    if project.get("hashes"):
        from . import studio_projects
        project = studio_projects.public_manifest(room) or {}
    if release.get("detail") and (not project or release.get("revision") == project.get("sha")):
        return release["detail"]
    if project:
        if pc.get("studio_launch"):
            from . import studio_launch
            launch = studio_launch.projection(room)
            if launch.get("detail"):
                return launch["detail"]
        sha = str(project.get("sha") or "")[:10]
        title = project.get("title") or room.d.get("name") or "Proyecto"
        version = f"{title} (`{sha}`)." if sha else f"{title}."
        checks = project.get("tests") or {}
        result = "Pruebas superadas." if checks.get("ok") is True else "Pruebas pendientes o fallidas."
        return " ".join(filter(None, (version, project.get("objective"), result, checks.get("summary"),
                                      project.get("next_step"))))
    return "No hay una mejora activa en esta sala. Dime qué quieres crear o mejorar."


def _report_continuity(room, pc, message_id):
    from . import paperclip_engine as engine
    ev = engine.orchestrator_announce(room, _idle_status(room, pc), reply=message_id,
                                      evidence={"kind": "task_status"},
                                      key=f"pc-status-{room.id}-{message_id}" if message_id is not None else None)
    return {"orchestrated": True, "action": "status", "event_id": ev}


def stop_release(room, reason, *, incomplete=False, announce=True):
    from . import paperclip_engine as engine
    chain = engine._pc(room).setdefault("auto_chain", {})
    state = "incomplete" if incomplete else "blocked"
    chain.update(active=False, finishing=False, paused=True, release_stage=state)
    chain.setdefault("release", {}).update(state=state, detail=reason)
    room.save()
    ev_id = None
    if announce:
        ev_id = engine.orchestrator_announce(
            room, reason, evidence={"kind": "release_blocked", "state": state,
                                    "revision": chain["release"].get("revision", "")})
    return {"action": "release_blocked", "released": False, "event_id": ev_id, "detail": reason}


def _release_snapshot(room, pc):
    """Freeze local evidence, never obtain a test result or a commit ID from model prose."""
    from .gitops import git
    target = room.status()["target"]
    revision = git(room.root, "rev-parse", "--verify", "refs/heads/" + target)
    files = set(git(room.root, "ls-tree", "-r", "-z", "--name-only", revision).split("\0")) - {""}
    check(files, "El repositorio no tiene archivos para entregar.")
    task = next((h for h in reversed(pc.get("history") or [])
                 if h.get("state") == "closed" and h.get("integrated_sha") == revision), {})
    project = room.d.get("studio_project") or {}
    if project.get("kind") == "scaffold" and task:
        from . import studio_projects
        project = studio_projects.public_manifest(room, refresh=True) or {}
    delivery = (task.get("deliveries") or [{}])[-1]
    source = project if project.get("sha") == revision else delivery
    artifact = project.get("artifact") or task.get("path") or ""
    scope = project.get("paths") or task.get("allowed_paths") or delivery.get("paths") or [artifact]
    return {"revision": revision, "target": target, "artifact": artifact,
            "criteria": list(project.get("criteria") or task.get("criteria") or []),
            "paths": [p for p in scope if p in files and valid_scope_path(p)],
            "tests": dict(source.get("tests") or {}), "issue_id": task.get("issue_id")}, task


def _reserve_release_review(room, pc, *, expected=""):
    from . import paperclip_engine as engine
    chain = pc["auto_chain"]
    try:
        frozen, _ = _release_snapshot(room, pc)
    except (ValueError, KeyError, RuntimeError, OSError, subprocess.TimeoutExpired):
        return stop_release(room, "No he podido verificar la rama y sus archivos en Git. Comprueba el repositorio y pulsa Finalizar versión.")
    if expected and expected != frozen["revision"]:
        return stop_release(room, "La rama cambió desde la entrega. Pulsa Finalizar versión para revisar la nueva.")
    revision = frozen["revision"]
    previous = chain.get("release") or {}
    if previous.get("revision") == revision:
        if expected and any(previous.get(k) != frozen[k] for k in ("artifact", "paths", "criteria", "target", "tests")):
            return stop_release(room, "El alcance cambió. Pulsa Finalizar versión para evaluar el nuevo encargo.")
        if previous.get("participants"):
            frozen["participants"] = previous["participants"]
    detail = f"Revisión final pendiente para `{revision[:10]}`. Solo se revisarán los criterios de esta entrega."
    chain.update(paused=False, active=True, finishing=True, release_stage="final_polish", consecutive_inconclusive=0)
    chain["release"] = dict(frozen, state="final_polish", owner=ORCHESTRATOR_NAME, detail=detail,
                            reserved_at=int(time.time()))
    event = engine.orchestrator_announce(
        room, detail, evidence={"kind": "release_finishing", "stage": "final_polish", "revision": revision,
                                "artifact": frozen["artifact"], "criteria": frozen["criteria"]})
    chain["release"]["event_id"] = event
    room.save()
    prompt = "@equipo Revisión final de la entrega. Contrasta los criterios con las pruebas. No abras nuevas mejoras."
    if frozen["artifact"]:
        prompt += f" Revisa #{frozen['artifact']}."
    return {"action": "run_final_polish", "event_id": event, "prompt": prompt}


def _verified_release(room, pc, release, revision, review):
    from .gitops import git
    frozen, task = _release_snapshot(room, pc)
    check(revision and revision == frozen["revision"] and release.get("target") == frozen["target"],
          "La rama cambió desde la revisión.")
    if review:
        check(revision == release.get("revision") and review.get("revision") == revision
              and review.get("release_id") == release.get("event_id")
              and all(release.get(k) == frozen[k] for k in ("artifact", "paths", "tests", "criteria", "issue_id")),
              "El dictamen no corresponde a esta versión.")
        replies = review["replies"]
        check(len(replies) == 2 and replies[1].get("reviewer") and not replies[0].get("reviewer")
              and replies[1]["agent"] != replies[0]["agent"] and replies[1].get("stance") == "agree"
              and all(not r.get("proposal") and r.get("stance") == "agree"
                      and not r["text"].lstrip().upper().startswith("[REVISAR]") for r in replies),
              "Falta un dictamen independiente y favorable sobre los criterios.")
    artifact, tests = frozen["artifact"], frozen["tests"]
    check(artifact and artifact in frozen["paths"] and (not review or artifact in review.get("inspected_paths", [])),
          "Falta un artefacto comprobado en la rama de entrega.")
    check(frozen["criteria"] and frozen["criteria"] == release.get("criteria"),
          "Los criterios de entrega faltan o han cambiado.")
    check(tests.get("ok") is True and tests.get("tested") is not False and str(tests.get("summary") or "").strip()
          and tests.get("summary") != "Validación estática correcta"
          and (not tests.get("sha") or tests["sha"] in (revision, task.get("approved_sha"))),
          "Faltan pruebas correctas sobre esta versión.")
    project = room.d.get("studio_project") or {}
    if project:
        from . import studio_projects
        manifest = studio_projects.public_manifest(room, refresh=True) or {}
        behavior = (tests.get("behavior") or {}).get(artifact) or {}
        functional = (behavior.get("ok") is True and behavior.get("tested") is True)
        check(manifest.get("sha") == revision and (manifest.get("status") == "verified" or functional),
              "Falta comprobar que el producto funcione en la versión entregada.")
    if project and project.get("sha") == revision:
        check(review, "Falta la revisión independiente de la aplicación.")
    else:
        approval = (task.get("approvals") or [{}])[-1]
        delivery = (task.get("deliveries") or [{}])[-1]
        sha = task.get("approved_sha")
        reviewer = (task.get("reviewer") or {}).get("agent_id")
        implementer = (task.get("implementer") or {}).get("agent_id")
        if not review:
            check(task.get("base_sha") == release.get("revision") and delivery.get("paths")
                  and set(delivery["paths"]).issubset(release["paths"]), "El ajuste cambió de alcance o de versión.")
        check(sha and sha == task.get("head_sha") == approval.get("sha") == delivery.get("sha")
              and approval.get("decision") == "approve" and reviewer == approval.get("reviewer_id")
              and reviewer and implementer and implementer != reviewer,
              "Falta una entrega integrada con revisión independiente del mismo commit.")
        check(git(room.root, "rev-parse", sha + "^{tree}") == git(room.root, "rev-parse", revision + "^{tree}"),
              "El contenido integrado difiere de lo revisado.")
    frozen["artifact_sha"] = git(room.root, "rev-parse", revision + ":" + artifact)
    return frozen


def complete_release_wrapup(room, *, closed_task=None, revision="", review=None):
    """A chat agreement can never replace validation of an integrated delivery."""
    from . import paperclip_engine as engine
    with engine._repo_lock(room.d["common"]):
        pc = engine._pc(room)
        chain = pc.setdefault("auto_chain", {})
        release = chain.get("release") or {}
        if not chain.get("finishing") or room.d.get("blocked") or chain.get("paused"):
            return {"released": False, "action": "superseded"}
        try:
            check(not pc.get("active_task") and not pc.get("pending_approvals"), "Queda trabajo pendiente.")
            if not review:
                check(closed_task and closed_task.get("issue_id") == release.get("adjustment_id")
                      and release.get("adjustment_id"), "La entrega no corresponde al ajuste final.")
            proof = _verified_release(room, pc, release, revision, review)
        except (ValueError, KeyError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            detail = str(exc)[:180] if isinstance(exc, ValueError) else "No pude verificar la entrega en Git."
            return stop_release(room, f"Cierre pendiente. {detail} Pulsa Finalizar versión cuando esté resuelto.")
        chain.update(active=False, finishing=False, paused=True, release_stage="done", consecutive_inconclusive=0)
        detail = (f"Versión local verificada. `{proof['artifact']}` en `{revision[:10]}`. "
                  + str(proof["tests"]["summary"])[:220])
        chain["release"] = dict(proof, state="done", detail=detail, owner=ORCHESTRATOR_NAME)
        room.save()
        event = engine.orchestrator_announce(room, detail, evidence={"kind": "release_ready", "sha": revision, **proof})
        return {"released": True, "event_id": event, "sha": revision, "files": proof["paths"]}


def request_finish_release(room, *, paperclip_client=None, hermes_client=None, resume_key=None):
    """Reserve one final review. Never override an approval or a rejection."""
    from . import paperclip_engine as engine
    from .dialogue_runner import pending_review
    with engine._repo_lock(room.d["common"]):
        pc = engine._pc(room)
        chain = pc.setdefault("auto_chain", {})
        current = release_status(room)
        if (current.get("state") in ("draining", "final_polish")
                or (resume_key and resume_key in chain.get("release_keys", []))):
            return {"action": "already_finishing", "event_id": current.get("event_id")}
        pending = pending_review(room)
        if (pc.get("chat_run") or pc.get("specialist_run")
                or (pending and pending["state"] not in ("stale", "incomplete"))):
            return {"action": "review_busy", "detail": "Hay una revisión pendiente en esta sala."}
        task = pc.get("active_task")
        if pc.get("pending_approvals") or (not task and engine._active_repo_task(room)[1]):
            return stop_release(room, "Hay un encargo o una autorización pendiente para este repositorio.")
        if task:
            if task["state"] in ("paused", "blocked", "retry_pending", "reopened"):
                res = engine.resume_task(room, paperclip_client=paperclip_client)
                if res.get("resumed") is False:
                    return stop_release(room, res.get("error") or "El encargo sigue detenido.")
            if task["state"] not in ("running", "ready", "approved", "retry_pending"):
                return stop_release(room, "Hay una decisión pendiente. Revisa el encargo antes de finalizar.")
            room.d["blocked"] = False
            chain.update(active=True, paused=False, finishing=True, release_stage="draining", consecutive_inconclusive=0)
            detail = f"El cierre espera a que termine el encargo sobre `{task['path']}`."
            chain["release"] = dict(state="draining", issue_id=task["issue_id"], detail=detail)
            room.save()
            event = engine.orchestrator_announce(
                room, detail, evidence={"kind": "release_finishing", "stage": "draining",
                                        "issue_id": task["issue_id"], "file": task["path"]})
            return {"action": "draining_active_task", "event_id": event}
        if (pc.get("idea_board") or {}).get("selected") and ideation_flow.room_phase(room) in (
                "idea_selected_unstarted", "prototype_retry_pending"):
            return stop_release(room, "El prototipo todavía no se ha entregado. Pide construir el prototipo antes de finalizar.")
        if room.d.get("blocked"):
            return {"action": "release_blocked", "detail": "Reanuda la sala antes de solicitar el cierre."}
        if resume_key:
            chain["release_keys"] = [*chain.get("release_keys", [])[-31:], resume_key]
        old_sha = current.get("revision") if current.get("state") == "incomplete" else ""
        return _reserve_release_review(room, pc, expected=old_sha)
