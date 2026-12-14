"""Create independent projects from user requests before analysing the source room.

The session lock of StoreDB excludes other processes. The per-request journal survives
a restart between creating the local Git repository and adopting it in a new room.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time

from . import studio_invoices
from .gitops import git, source
from .store import check, safe
from .studio_templates import SCAFFOLD_NEXT_STEP, fold, kind_for, starter, verify_starter

_creation_lock = threading.RLock()
_server_lock = threading.Lock()
_servers = {}
_ASK = "¿Qué debe permitir hacer y quién la usará?"
_ACTION = (r"(?:crea(?:d|r|me|nos|s|se|rme|ran|reis)?|constru(?:ye|id|ir|yeme)|haz(?:me|nos)?|haced|hacer|"
           r"desarrolla(?:d|r|me)?|monta(?:d|r|me)?|prepara(?:d|r|me)?|programa(?:d|r|me)?|inicia(?:d|r)?|"
           r"quiero|necesito|nuev[oa])")
_PRODUCT = (r"(?:app|aplicacion|programa|proyecto|pagina(?: web)?|web|sitio(?: web)?|landing|portfolio|"
            r"juego|videojuego|simulador|script|automatizacion|herramienta|bot|api|servicio|sistema|"
            r"plataforma|cli|software|panel|tienda|intranet|dashboard|extension)")
_REQUEST = re.compile(
    r"^(?:(?:por favor|dekaz|equipo|me gustaria|quiero|necesito|podrias?|puedes?|podeis|vamos a|que|"
    r"@[a-z0-9_-]+)[,!: ]+)*" + _ACTION
    + r"\s+(?:(?:un[ao]?|otr[oa]|mi|nuev[oa]|segund[oa]|primer[ao]?|propio|propia|desde (?:cero|0)|"
    r"copia (?:del|de la|de mi))\s+){0,4}"
    + r"(?P<product>" + _PRODUCT + r")\b")
_NOUN = re.compile(r"^(?:(?:un[ao]?|otr[oa]|segund[oa]|mi|nuev[oa])\s+){0,2}(?P<product>" + _PRODUCT + r")\b")
_HERE = re.compile(
    r"(?:(?:@?dekaz|@?equipo|por favor|pues|vale|ahora)[, ]+)*"
    r"(?:(?:quiero|necesito) que (?:lo|la) (?:hagas?|hagais|hagan|crees?|creeis|creen)|"
    r"(?:haz|haced|crea|cread|desarrolla|implementa)(?:lo|la)) "
    r"(?:(?:aqui|aca)(?: mismo)?|(?:(?:aqui|aca),? )?en est[ae](?: mism[oa])?"
    r"(?: (?:proyecto|repo(?:sitorio)?|chat|sala|carpeta))?)(?:,? por favor)?")
_LOCAL = re.compile(r"\b(?:en|a|para|de|dentro de)\s+(?:est[ae]|el actual|la actual)\s+"
                    r"(?:repo(?:sitorio)?|app|aplicacion|proyecto|rama|carpeta|archivo|web|codigo|sala|chat)\b"
                    r"|\b(?:aqui|aca|en est[ae])[ .,!]*$")
_TARGET = re.compile(r"https?://|github\.com/|(?:^|[\s,])#\S+", re.I)
_VAGUE = re.compile(r"^(?:(?:app|proyecto|aplicacion|programa|herramienta|sistema|software|movil|web|"
                    r"local|de|una?|nuevo|nueva|para|escritorio|android|ios|sencill[oa]|simple|desde|cero|0|"
                    r"en|python|y|basico|basica|quiero|crear|con|datos)\b[\s.,!?]*)+$")


def is_creation_request(text):
    """Match explicit new-product requests, not edits, links or quoted questions."""
    value = fold(text or "").strip(" !,")
    if _LOCAL.search(value) or _TARGET.search(value) or re.search(r"\b(?:no|nunca)\s+(?:quiero|crees?|crear)\b", value):
        return False
    return bool(_REQUEST.match(value))


def is_current_request(room, text):
    """A local follow-up can only refer to an existing Studio scaffold."""
    project = room.d.get("studio_project") if room else None
    if not project or project.get("kind") != "scaffold" or room.engine() != "paperclip":
        return False
    value = fold(text or "").strip(" .!,")
    if _HERE.fullmatch(value):
        return True
    # A repeat of the original short brief or an explicit local destination is safe
    # only when the complete goal still matches. Leave unrelated edits to the chat.
    if not project.get("objective") or _TARGET.search(value):
        return False
    local = _LOCAL.search(value)
    if not (_NOUN.match(value) or (local and _REQUEST.match(value))):
        return False
    goal = text
    if local:
        if local.end() != len(value):
            return False
        goal = " ".join(text.strip(" .!,").split()[:-len(local[0].split())])
    intent, separate = _intent(goal)
    return not separate and bool(intent[-1]) and intent == _intent(project["objective"])[0]


def matches_request(room, text, origin_channel="master"):
    from .master_orchestrator import forbids_commit
    if forbids_commit(text):
        return False
    if is_current_request(room, text) or is_creation_request(text):
        return True
    if room is None or (room.d.get("studio_draft") or {}).get("channel") != origin_channel:
        return False
    value = fold(text or "").strip(" .!,")
    return bool(re.match(r"^(?:para |que (?:pueda|permita|sirva)|de |quiero (?:que|poder)|"
                         r"facturas?\b|guardar\b|gestionar\b|registrar\b|organizar\b|automatizar\b|"
                         r"necesito (?:guardar|gestionar)|(?:una? )?(?:app|aplicacion|web|juego)\b)", value)
                and not _LOCAL.search(value) and not _TARGET.search(value))


def _intent(objective):
    """Keep the entire purpose, product family and platform. Names and slugs can be truncated."""
    # Normalize Spanish instructions without dropping Unicode names or symbols from the objective.
    value = " ".join(objective.casefold().split()).strip(" .!,")
    value = value.translate(str.maketrans("áéíóú", "aeiou"))
    match = _REQUEST.match(value) or _NOUN.match(value)
    product = match["product"] if match else "proyecto"
    if product in ("app", "aplicacion", "proyecto"):
        product = "app"
    elif product in ("pagina", "pagina web", "sitio", "sitio web"):
        product = "web"
    tail = value[match.end():].strip(" .!,") if match else value
    separate = bool(match and re.search(r"\b(?:otr[oa]|segund[oa]|copia)\b", match[0]))
    purpose = re.sub(r"^(?:aparte|separad[oa]|independiente|distint[oa]|nuev[oa])\b", "", tail)
    purpose = re.sub(r"\ben otr[ao] (?:sala|chat|carpeta|repo(?:sitorio)?)$", "", purpose)
    separate = separate or purpose != tail
    tail = purpose.strip(" .!,")
    tail = re.sub(r"^desde (?:cero|0)\b", "", tail).strip(" .!,")
    tail = re.sub(r"^(?:para|de|sobre)\s+", "", tail)
    purpose = re.sub(r"\s+desde (?:cero|0)$", "", tail).strip(" .!,")
    return (kind_for(objective), product, purpose), separate


def _destinations(store, room, objective):
    intent, separate = _intent(objective)
    if separate or not intent[-1]:
        return []
    matches = []
    for candidate in list(store.rooms.values()):
        project = candidate.d.get("studio_project") or {}
        if (project.get("objective") and candidate.engine() == "paperclip"
                and _intent(project["objective"])[0] == intent):
            if candidate is room:
                return [room]
            matches.append(candidate)
    return matches


def _journal(store, key):
    row = store.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else {}


def _record(store, key, data):
    with store.db:
        store.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, json.dumps(data)))


def _identity(source, request_id, channel):
    check(request_id is not None and str(request_id).strip(), "La petición necesita un identificador estable.")
    encoded = json.dumps([source.id if source else None, channel, str(request_id)]).encode()
    return "studio:new:" + sha256(encoded).hexdigest()


def has_receipt(room, request_id, origin_channel="master"):
    """Include retries of an already consumed draft answer after a lost response."""
    if not room or not request_id:
        return False
    key = _identity(room, request_id, origin_channel)
    return bool(_journal(room.store, key) or _journal(room.store, key + ":clarification")
                or _journal(room.store, key + ":destination"))


def _base(store, configured):
    base = Path(configured or os.environ.get("DOTCHAT_PROJECTS_DIR") or store.home.parent / "Proyectos").expanduser()
    check(base.is_absolute(), "La raíz de proyectos debe ser una ruta absoluta local.")
    base = base.resolve()
    check(not base.anchor.startswith("\\\\")
          and not any(os.path.lexists(p / ".git") for p in (base, *base.parents))
          and not any(base.is_relative_to(Path(room.root).resolve()) for room in store.rooms.values()),
          "Elige una raíz local fuera de los repositorios existentes para crear proyectos.")
    return base


def _hashes(content):
    return {name: sha256(value.encode()).hexdigest() for name, value in content.items()}


def _intact(path, spec):
    """Require the original tree on disk, the recorded commit and no symlink redirects."""
    try:
        if path.resolve(strict=True) != path or not (path / ".git").is_dir() or (path / ".git").resolve() != path / ".git":
            return False
        for name, expected in spec["hashes"].items():
            candidate = path / name
            if (candidate.parent != path or candidate.resolve(strict=True) != candidate or not candidate.is_file()
                    or candidate.stat().st_size > 96000 or sha256(candidate.read_bytes()).hexdigest() != expected):
                return False
        return (spec["artifact"] in spec["hashes"] and git(path, "rev-parse", "HEAD") == spec["sha"]
                and not git(path, "status", "--porcelain", "--untracked-files=no"))
    except (OSError, KeyError, TypeError, ValueError, subprocess.TimeoutExpired):
        return False


def verify_artifact(room):
    spec = room.d.get("studio_project") or {}
    return bool(spec.get("status") == "verified" and spec.get("tests", {}).get("ok")
                and spec.get("path") == room.root and _intact(Path(room.root), spec))


def _reviewed_task(room, revision):
    history = room.d.get("paperclip", {}).get("history") or []
    task = next((t for t in reversed(history) if t.get("state") == "closed"
                 and t.get("integrated_sha") == revision and t.get("target") == "main"), {})
    approval = (task.get("approvals") or [{}])[-1]
    delivery = (task.get("deliveries") or [{}])[-1]
    reviewer = (task.get("reviewer") or {}).get("agent_id")
    author = (task.get("implementer") or {}).get("agent_id")
    approved = task.get("approved_sha") or ""
    tests = delivery.get("tests") or {}
    if not (reviewer and reviewer == approval.get("reviewer_id") and author and author != reviewer
            and approval.get("decision") == "approve" and re.fullmatch("(?:[0-9a-f]{40}|[0-9a-f]{64})", approved)
            and approved == task.get("head_sha") == approval.get("sha") == delivery.get("sha")
            and tests.get("ok") is True and tests.get("summary")):
        return None
    if approved != revision and (git(room.root, "rev-parse", approved + "^{tree}")
                                 != git(room.root, "rev-parse", revision + "^{tree}")):
        return None
    return task


def _current_manifest(room, spec):
    """Reconstruct evidence without changing the original, versioned starter receipt."""
    if verify_artifact(room):
        return spec
    pending = dict(spec, status="pending", open_mode="none", sha="", run_command="",
                   tests={"ok": False, "summary": "La entrega ha cambiado desde la última comprobación."},
                   next_step="Revisa los cambios locales y vuelve a comprobar la entrega.")
    root = Path(room.root)
    try:
        if (spec.get("path") != room.root or root.resolve(strict=True) != root
                or not (root / ".git").is_dir() or (root / ".git").resolve() != root / ".git"
                or git(root, "symbolic-ref", "HEAD") != "refs/heads/main"):
            return pending
        sha = git(root, "rev-parse", "HEAD")
        if git(root, "status", "--porcelain", "--untracked-files=no"):
            return pending
        if sha == spec["sha"]:
            return spec if spec["status"] != "verified" and _intact(root, spec) else pending
        task = _reviewed_task(room, sha)
        if not task:
            return pending
        artifact = spec["artifact"]
        if spec.get("kind") == "scaffold":
            implemented = task.get("allowed_paths") or [task.get("path")]
            artifact = next((name for name in ("app.py", "index.html") if name in implemented), None)
            if not artifact:
                from . import studio_handoff
                if (studio_handoff.product_base(room) == sha
                        and not git(root, "status", "--porcelain", "--untracked-files=all")):
                    pending.update(status="scaffold", sha=sha,
                                   tests={"ok": False, "summary": "Solo se ha comprobado la documentación."},
                                   next_step="Falta crear y probar la primera versión de la aplicación.")
                return pending
            pending.update(artifact=artifact, paths=implemented)
        disk = root / artifact
        blob = source(root, sha, artifact).encode()
        if disk.resolve(strict=True) != disk or disk.stat().st_size != len(blob) or disk.read_bytes() != blob:
            return pending
        tests = task["deliveries"][-1]["tests"]
        pending.update(sha=sha, code_updated=True, criteria=task.get("criteria") or spec["criteria"],
                       tests={"ok": False, "summary": tests["summary"] + " · Arranque de esta versión sin comprobar."},
                       next_step="Código actualizado y revisado. Comprueba el funcionamiento antes de usarlo.")
        if spec["kind"] == "invoice" and artifact == "app.py":
            trusted = Path(studio_invoices.__file__).read_text(encoding="utf-8").encode()
            if (blob == trusted and sha256(blob).hexdigest() == spec["hashes"][artifact]
                    and spec.get("status") == "verified" and spec.get("tests", {}).get("ok")):
                # Only ancillary files changed. The launcher will retest the bundled app.
                pending.update(status="verified", open_mode="app",
                               tests={"ok": True, "summary": "Aplicación idéntica a la comprobada en "
                                      + spec["sha"][:10] + ". " + tests["summary"]},
                               next_step="Código actualizado. Al abrir se comprobará de nuevo la aplicación local.")
            else:
                pending["run_command"] = "python -I -B app.py"
                pending["next_step"] = ("Código actualizado. Revisa app.py antes de ejecutarlo manualmente. "
                                        "Dot Chat no inicia automáticamente código modificado.")
        elif spec["kind"] == "cli" and artifact == "report.py":
            pending["run_command"] = "python -I -B report.py ."
        elif spec["kind"] == "scaffold" and artifact == "app.py":
            pending["run_command"] = "python -I -B app.py"
        elif spec["kind"] in ("web", "game", "scaffold") and artifact == "index.html":
            behavior = (tests.get("behavior") or {}).get(artifact) or {}
            if (behavior.get("tested") is True and behavior.get("ok") is True and not behavior.get("pending")
                    and tests.get("sha") == task["approved_sha"] and behavior.get("summary")):
                # Only a behavioural test produced by the isolated browser qualifies, never HTML syntax.
                pending.update(status="verified", open_mode="preview",
                               tests={"ok": True, "summary": behavior["summary"]},
                               next_step="Abre la vista previa de la versión integrada.")
        return pending
    except (OSError, KeyError, TypeError, ValueError, subprocess.TimeoutExpired):
        return pending


def _display_stamp(room, spec):
    root = Path(room.root)
    history = room.d.get("paperclip", {}).get("history") or []
    parts = [room.root, spec.get("sha"), spec.get("status"), (spec.get("tests") or {}).get("ok"), len(history),
             history[-1].get("integrated_sha") if history else None]
    for file in (".git/HEAD", ".git/refs/heads/main", ".git/packed-refs", ".git/index",
                 "index.html", "app.py", *(spec.get("hashes") or {})):
        try:
            st = (root / file).lstat()
            parts.append((st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size))
        except OSError:
            parts.append(None)
    return tuple(parts)


def public_manifest(room, *, refresh=False):
    """Cache only UI projections. Opening or releasing an artifact always validates again."""
    spec = room.d.get("studio_project")
    if not spec:
        return None
    stamp = _display_stamp(room, spec)
    cached = getattr(room, "_studio_display", None)
    if not refresh and cached and cached[0] == stamp and time.monotonic() < cached[1]:
        current = cached[2]
    else:
        current = _current_manifest(room, spec)
        if current.get("open_mode") != "app" or current.get("status") != "verified":
            stop_project(room)
        if stamp == _display_stamp(room, spec):
            room._studio_display = (stamp, time.monotonic() + 15, current)
    if current.get("status") == "scaffold" and current.get("next_step", "").startswith("Escribe «Sigue»"):
        pc = room.d.get("paperclip") or {}
        started = pc.get("studio_handoff") or pc.get("active_task") or pc.get("history")
        # An older README and its delivery hashes stay intact, only the on-screen hint changes.
        return dict(current, next_step="Consulta la actividad del primer hito en esta sala." if started
                    else SCAFFOLD_NEXT_STEP)
    return current


def _provision(store, key, entry, spec, content):
    path = Path(entry["path"])
    check(not os.path.lexists(path), "La carpeta ya existe. No he modificado su contenido.")
    check(_hashes(content) == spec["hashes"], "Cambió la plantilla. Crea otro proyecto para usar la nueva versión.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".studio-", dir=path.parent) as temp:
        stage = Path(temp)
        git(stage, "init", "-q", "-b", "main")
        for name, body in content.items():
            (stage / name).write_bytes(body.encode())
        git(stage, "add", "--", *content)
        git(stage, "commit", "-qm", "Dot Chat · Base local de " + spec["title"])
        spec["sha"] = git(stage, "rev-parse", "HEAD")
        spec["tests"] = verify_starter(spec, content)
        spec["status"] = ("verified" if spec["tests"]["ok"] else
                          "scaffold" if spec["kind"] == "scaffold" else "pending")
        entry["project"] = spec
        _record(store, key, entry)
        check(not os.path.lexists(path), "La carpeta de destino ya existe.")
        stage.rename(path)


def create_project(store, objective, *, request_id, source_room=None, origin_channel="master", project_root=None):
    """Register a new Git project exactly once. Never copy a room, secrets or consent."""
    objective = safe(objective, 1000).strip()
    key = _identity(source_room, request_id, origin_channel)
    with _creation_lock:
        entry = _journal(store, key)
        if entry:
            check(entry["objective"] == objective, "El identificador corresponde a un objetivo distinto.")
            if entry.get("room_id"):
                check(entry["room_id"] in store.rooms, "La sala original ya no está disponible.")
                return store.rooms[entry["room_id"]]
            spec = entry["project"]
            path = Path(entry["path"])
            check(path.parent == _base(store, path.parent), "La ubicación del proyecto ha cambiado.")
            content = None
        else:
            spec, content = starter(objective)
            slug = re.sub("[^a-z0-9]+", "-", fold(spec["title"])).strip("-")[:35] or "proyecto"
            path = _base(store, project_root) / ("dp-" + slug + "-" + key[-12:])
            spec.update(path=str(path), objective=objective, hashes=_hashes(content), origin="local_template")
            entry = dict(objective=objective, path=str(path), project=spec,
                         preset_at_creation=store.get_prefs().get("studio_nvidia_default") is True)
            _record(store, key, entry)
        if not os.path.lexists(path):
            if content is None:
                _, content = starter(objective)
            _provision(store, key, entry, spec, content)
        check(spec.get("sha") and _intact(path, spec),
              "El destino ya existe o ha cambiado. No lo he sobrescrito ni adoptado.")
        previous_ids = set(store.rooms)
        room = store.register_or_adopt(str(path), project_name=spec["title"], objective=objective, engine="paperclip",
                                       studio_kind=spec.get("kind", ""))
        room.d["studio_project"] = spec
        from . import opencode_settings
        use_default = room.id not in previous_ids and entry.get("preset_at_creation") is True
        if not opencode_settings.apply_studio_defaults(room, source_room, newly_created=use_default):
            room.save()
        if origin_channel == "master":
            message = room.human(objective, request_id=key + ":objective")
        else:
            message = room.dekaz_message(objective, request_id=key + ":objective", dot_request=True)
        room.event("Dekaz", _report(spec), key=key + ":created", reply=message, coordination=True,
                   evidence=dict(kind="studio_project", sha=spec["sha"], tests=spec["tests"], artifact=spec["artifact"]))
        entry["room_id"] = room.id
        entry["message_id"] = message
        _record(store, key, entry)
        return room


def _report(spec):
    first = ("He creado la sala " + spec["title"] + " en un proyecto independiente. "
             + ("Primera entrega local a partir de una plantilla. " if spec["kind"] != "scaffold" else ""))
    return first + spec["tests"]["summary"].rstrip(".") + ". " + spec["next_step"]


def _existing_result(store, room, key, receipt):
    """Replaying the order must keep the original destination even if more rooms now match."""
    ids = receipt["ids"]
    if len(ids) == 1:
        target = store.rooms.get(ids[0])
        check(target and target.d.get("studio_project"), "La sala original ya no está disponible.")
        project = target.d["studio_project"]
        report = ("Seguimos en esta sala sin crear otra copia." if target is room else
                  "Ya existe un proyecto con ese objetivo. Abre su sala para continuar allí.")
        result = dict(action="project_reused", room_id=target.id, project=project, text=report,
                      message_id=receipt["message_id"] if target is room else None)
    else:
        candidates = [dict(id=r.id, name=r.d["studio_project"]["title"], root=Path(r.root).name)
                      for rid in ids if (r := store.rooms.get(rid)) and r.d.get("studio_project")]
        report = ("Hay varios proyectos con ese objetivo. Abre la sala que quieras usar y escribe «Hazlo aquí». "
                  "Para empezar por separado, pide «Crea otro proyecto» e indica el objetivo.")
        result = dict(action="clarify_destination", room_id=None, project=None, text=report,
                      message_id=None, candidates=candidates)
    if room:
        link = result["room_id"]
        room.event("Dekaz", report, key=key + ":destination-link", reply=receipt["message_id"], coordination=True,
                   **({"project_room_id": link} if link and link != room.id else {}))
    return result


def handle_request(room, text, *, message_id, request_id=None, origin_channel="master", force=False, store=None,
                   restart=False):
    """Resolve destination before touching any existing project sources."""
    from .master_orchestrator import forbids_commit
    check(not force or not forbids_commit(text), "Crear un proyecto incluye un commit inicial. Puedes pedir un análisis en el chat.")
    store = room.store if room else store
    check(store is not None, "No hay una sesión local para crear el proyecto.")
    identity = request_id if request_id is not None else message_id
    key = _identity(room, identity, origin_channel)
    # Lookup and creation are one operation even for different request IDs sent simultaneously.
    with _creation_lock:
        return _resolve_request(store, room, key, identity, text, message_id, origin_channel, force, restart)


def _resolve_request(store, room, key, identity, text, message_id, origin_channel, force, restart):
    receipt = _journal(store, key + ":destination")
    if receipt:
        check(receipt["utterance"] == text.strip(), "El identificador corresponde a un mensaje distinto.")
        return _existing_result(store, room, key, receipt)
    pending = _journal(store, key)
    asked = _journal(store, key + ":clarification")
    if not (force or pending or asked or matches_request(room, text, origin_channel)):
        return None
    text = safe(text, 1000).strip()
    here = is_current_request(room, text)
    check(not _TARGET.search(text) and (here or not _LOCAL.search(fold(text))),
          "El nuevo proyecto debe estar separado. Para usar una ruta o URL, vincula su repositorio.")
    if asked:
        check(asked["text"] == text, "El identificador corresponde a un objetivo distinto.")
        return dict(action="clarify_project", room_id=room.id if room else None, text=_ASK, project=None)
    draft_key = "studio:draft:" + str(origin_channel)
    previous = (room.d.get("studio_draft") if room else _journal(store, draft_key)) or {}
    own_draft = previous.get("channel") == origin_channel
    draft = previous if own_draft and not restart else {}
    value = fold(text).strip(" .!,")
    match = _REQUEST.match(value)
    tail = value[match.end():].strip(" .!,") if match else value
    specific = bool(tail and not _VAGUE.fullmatch(tail))
    if not pending and not specific:
        entry = dict(channel=origin_channel, text=text, id=key)
        if room:
            room.d["studio_draft"] = entry
            room.save()
            room.event("Dekaz", _ASK, key=key + ":ask", reply=message_id, coordination=True)
        else:
            _record(store, draft_key, entry)
        _record(store, key + ":clarification", entry)
        return dict(action="clarify_project", room_id=room.id if room else None, text=_ASK, project=None)
    objective = text if match or not draft or text.startswith(draft["text"] + "\n") else draft["text"] + ". " + text
    if pending.get("utterance"):
        check(pending["utterance"] == text, "El identificador corresponde a un mensaje distinto.")
        objective = pending["objective"]
    if not pending:
        matches = [room] if here else _destinations(store, room, objective)
        if matches:
            receipt = dict(utterance=text, objective=room.d["studio_project"]["objective"] if here else objective,
                           ids=[r.id for r in matches], message_id=message_id, channel=origin_channel)
            _record(store, key + ":destination", receipt)
            if own_draft:
                if room:
                    room.d.pop("studio_draft", None)
                    room.save()
                else:
                    _record(store, draft_key, {})
            return _existing_result(store, room, key, receipt)
    project_room = create_project(store, objective, request_id=identity, source_room=room, origin_channel=origin_channel)
    record = _journal(store, key)
    if "utterance" not in record:
        _record(store, key, {**record, "utterance": text})
    project = project_room.d["studio_project"]
    report = _report(project)
    if room:
        if own_draft and not pending.get("room_id"):
            room.d.pop("studio_draft", None)
            room.save()
        room.event("Dekaz", report, key=key + ":link", reply=message_id, project_room_id=project_room.id,
                   coordination=True)
    elif own_draft and not pending.get("room_id"):
        _record(store, draft_key, {})
    return dict(action="project_created", room_id=project_room.id, text=report, project=project,
                message_id=record.get("message_id"))


def launch_project(room):
    """Only serve the bundled, verified invoice app, never import repository code."""
    receipt = room.d.get("studio_project") or {}
    check(receipt.get("kind") == "invoice" and receipt.get("artifact") == "app.py", "Proyecto no ejecutable.")
    spec = _current_manifest(room, receipt)
    if spec.get("status") != "verified" or spec.get("open_mode") != "app":
        stop_project(room)
        raise ValueError("Para abrir Facturas necesito la misma versión que superó la prueba.")
    trusted = Path(studio_invoices.__file__).read_text(encoding="utf-8").encode()
    check(sha256(trusted).hexdigest() == spec["hashes"]["app.py"], "La aplicación cambió desde su verificación.")
    if spec["sha"] != receipt["sha"]:
        proof = verify_starter(*starter("Aplicación de facturas"))
        check(proof.get("ok") and _current_manifest(room, receipt).get("sha") == spec["sha"],
              "No he podido volver a verificar la aplicación de facturas.")
    path = Path(room.root) / "facturas.sqlite"
    for db_file in [path, *(Path(str(path) + suffix) for suffix in ("-wal", "-shm", "-journal"))]:
        check(not os.path.lexists(db_file) or (db_file.resolve() == db_file and db_file.is_file()
                                              and db_file.stat().st_nlink == 1),
              "La base de datos debe ser un archivo local sin enlaces.")
    with _server_lock:
        if room.root not in _servers:
            server = studio_invoices.make_server(path)
            thread = threading.Thread(target=server.serve_forever, args=(.1,), daemon=True)
            thread.start()
            _servers[room.root] = (server, thread)
        return dict(url=_servers[room.root][0].url, sha=spec["sha"], room_id=room.id)


def _stop(root):
    running = _servers.pop(root, None)
    if running:
        server, thread = running
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def stop_project(room):
    with _server_lock:
        _stop(room.root)


def stop_all():
    with _server_lock:
        for root in list(_servers):
            _stop(root)
