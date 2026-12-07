"""One supervised, read-only consultation shared by all rooms and connectors."""
import json
from pathlib import PurePosixPath
import re
import subprocess
import unicodedata

from dotkit.config import plan_for
from dotkit.engine import assignment
from dotkit.inspection import _git, _LANG, _SENSITIVE, _SKIP
from .evidence import is_test_file, signals, validate_change
from .gitops import git, source
from .store import check, safe

_DOCS = {"md": "Markdown", "rst": "reStructuredText", "txt": "Texto"}


def execute_requested(text):
    """Only an explicit instruction to change the linked project can start code work."""
    if "?" in text or "¿" in text:
        return False
    text = " ".join(text.casefold().strip(" ¡.!").split())
    return bool(re.fullmatch(
        r"(?:dekaz,? )?(?:por favor,? )?(?:(?:quiero que |necesito que )?"
        r"(?:mejora|mejorad|mejores|mejoréis|mejoren|mej[oó]ralo|mejoradlo)"
        r"(?: esto| (?:el |este |mi |nuestro )?(?:proyecto|c[oó]digo|repo(?:sitorio)?|chat|programa|app))?"
        r"|(?:aplica|aplicad|implementa|implementad|ejecuta|ejecutad) (?:una |la primera |la siguiente )mejora"
        r"(?: (?:en|para) (?:el |este |mi )?proyecto)?)"
        r"(?:,? por favor)?", text))


def requested(text):
    if execute_requested(text) or verification_requested(text):
        return True
    text = " ".join(text.casefold().strip(" ¿¡.!?").split())
    return bool(re.fullmatch(
        r"(?:dekaz,? )?(?:por favor,? )?(?:puedes? |quiero que |vamos a )?(?:"
        r"(?:sigue |contin[uú]a )?(?:mejorando|mejora|mejorar|mejores|mejorad|mej[oó]ralo)"
        r"(?: esto| (?:el |este |mi )?(?:proyecto|c[oó]digo|repo(?:sitorio)?|chat|programa|app))?"
        r"|qu[eé] (?:mejorar[ií]as|mejorar[ií]ais|mejoras? (?:har[ií]as|har[ií]ais|propones))"
        r"(?: (?:en )?(?:el |este |mi )?(?:proyecto|c[oó]digo|chat|repo(?:sitorio)?))?"
        r"|(?:busca|prop[oó]n(?:me)?|prepara|sugiere|buscad|dame) (?:la |una |otra |alguna )?(?:siguiente |primera )?mejoras?"
        r"(?: (?:para|en) (?:este |el |mi )?proyecto)?"
        r"|(?:analiza|revisa|revisad|analizar|revisar) (?:este |el |mi )?(?:proyecto|c[oó]digo|repo(?:sitorio)?)"
        r"(?:, elige el equipo adecuado)?"
        r"(?: (?:y |para )(?:busca|prepara|prop[oó]n|buscar|proponer) (?:una |la primera )?mejoras?)?)"
        r"(?:,? por favor)?", text))


def verification_requested(text):
    query = " ".join(text.casefold().strip(" ¡!.").split())
    return bool(re.fullmatch(r"(?:compru[eé]balo|verif[ií]calo|comprueba eso|verifica eso)"
                             r"(?: entonces| ahora| por favor)?", query))


def team(room, message):
    from .teams import task_needs

    status, state = room.state()
    check(not status["paused"], "Proyecto en pausa.")
    check(not status["task"], "Ya hay una mejora activa. Consulta el turno en Estado y versiones.")
    config = state["config"]
    sha = git(room.root, "rev-parse", "refs/heads/" + status["target"])
    report = inspect(room.root, sha, include_docs="docs" in config["brief"]["needs"],
                     withdrawn=state.get("withdrawn", ()))
    needs = task_needs(room, report)
    plan = plan_for(config, needs)
    members = room.store.members

    def choose(profiles):
        for profile in profiles:
            for mid in room.d["members"]:
                if members[mid]["profile"] == profile:
                    return mid
        raise ValueError("Falta un participante con perfil " + " o ".join(profiles) + ". Pulsa Añadir agente.")

    lead = choose(plan["execute"])
    reviewer = choose([plan["verify"]])
    check(lead != reviewer, "Falta una revisión independiente.")
    return dict(message=message, lead=lead, reviewer=reviewer, step=0, state=status["state_commit"],
                sha=sha, report=report, needs=needs)


def validate(room, turn, status):
    check(turn["state"] == status["state_commit"] and not status["task"] and not status["paused"]
          and turn["sha"] == git(room.root, "rev-parse", "refs/heads/" + status["target"]),
          "Cambió la versión o el estado del proyecto. Pide una nueva revisión.")
    check(all(turn[k] in room.d["members"] for k in ("lead", "reviewer")), "El equipo ha cambiado.")


def findings(lang, code):
    """Compatibility view. Only fixed descriptions may go into public prompts."""
    for finding in signals(lang, code):
        yield (finding["score"], finding["line"], finding["fact"], finding["goal"], finding["criteria"])


def _reports(path, lang, body, sha):
    test = is_test_file(path)
    for item in signals(lang, body, test):
        # Keep the exact location local. The report is used to validate the candidate
        # against this original version even after a change in line numbers.
        suffix = item["symbol"] or f"línea {item['line']}"
        title = f"{item['goal']} · {suffix[:160]}"
        rank = item.pop("score") - (20 if test else 0)
        yield rank, dict(item, path=path, language=lang, sha=sha, is_test=test, title=title,
                         actionable=item["rule"] not in ("sample", "todo", "silent-except"))


def _matching_reports(path, lang, body, sha, title):
    for rank, item in _reports(path, lang, body, sha):
        legacy = title == "Limitar la espera del proceso externo" and item["rule"] == "timeout"
        if not title or title in (item["title"], item["goal"]) or legacy:
            yield rank, item


def recover_report(root, base_sha, path, title=""):
    """Reconstruct an old draft from its pinned blob, never from a moving checkout."""
    body = source(root, base_sha, path)
    suffix = PurePosixPath(path).suffix.lower()[1:]
    lang = _LANG.get(suffix) or _DOCS.get(suffix)
    if not lang:
        return None
    matches = list(_matching_reports(path, lang, body, base_sha, title))
    if not matches:
        return None
    _, chosen = max(matches, key=lambda pair: pair[0])
    return dict(chosen, count=1, editable=True)


def _finding_identity(report):
    return tuple(report.get(k) for k in ("path", "rule", "symbol", "anchor", "occurrence"))


def _withdrawn_findings(repo, withdrawn):
    """Resolve rejected archived findings from immutable Git blobs, without relying on titles alone."""
    excluded = set()
    for task in withdrawn:
        reviews = [item for item in task["reviews"] if item["decision"] == "reject"]
        if not reviews:
            continue
        base = task["base"]
        # A previous delivery may have changed the wrong location. Start with the
        # final rejected version and require evidence before blocking a finding.
        revision = reviews[-1]["sha"]
        try:
            paths = git(repo, "diff", "--name-only", "-z", "--no-ext-diff", base, revision, raw=True)
            path, separator, extra = paths.decode("utf8").partition("\0")
            if not path or not separator or extra:
                continue
            suffix = PurePosixPath(path).suffix.lower()[1:]
            lang = _LANG.get(suffix) or _DOCS.get(suffix)
            if not lang:
                continue
            original = source(repo, base, path)
            matches = [report for _, report in _matching_reports(path, lang, original, base, task["title"])
                       if report["actionable"]]
            if len(matches) > 1:
                # Older task titles might omit the affected symbol or occurrence.
                # Match the actual edit before suppressing one of those findings.
                changed = source(repo, revision, path)
                confirmed = []
                for report in matches:
                    try:
                        validate_change(path, original, changed, report)
                    except (ValueError, SyntaxError, RecursionError):
                        continue
                    confirmed.append(report)
                matches = confirmed
            if len(matches) == 1:
                excluded.add(_finding_identity(matches[0]))
        except (ValueError, OSError, RecursionError, subprocess.SubprocessError):
            continue
    return excluded


def inspect(repo, sha, *, include_docs=False, withdrawn=()):
    excluded_assignments = {assignment(task) for task in withdrawn}
    excluded_findings = _withdrawn_findings(repo, withdrawn)
    entries = []
    for row in _git(repo, "ls-tree", "-rlz", sha).split(b"\0"):
        if not row.startswith((b"100644 blob ", b"100755 blob ")):
            continue
        header, raw = row.split(b"\t", 1)
        _, _, oid, size = header.split()
        path = raw.decode("utf8", "replace")
        file = PurePosixPath(path)
        suffix = file.suffix.lower()[1:]
        lang = _LANG.get(suffix) or (include_docs and _DOCS.get(suffix))
        if (not lang or not 0 < int(size) <= 64000 or _SENSITIVE.search(path)
                or any(part.startswith(".") or part in _SKIP for part in file.parts)
                or not path.isprintable() or len(path) > 200):
            continue
        entries.append((is_test_file(path), int(size) > 12000, path, lang, oid))
    check(entries, "No hay código versionado apto para la inspección local. Revisa el alcance del proyecto.")
    # Bound each Git response and the total work of this interactive check; surface partial coverage.
    entries.sort()
    best, rank, count = None, -100, 0
    limit = 256
    for offset in range(0, min(len(entries), limit), 32):
        batch = entries[offset:offset + 32]
        data = _git(repo, "cat-file", "--batch", data=b"".join(row[-1] + b"\n" for row in batch))
        cursor = 0
        for _, _, path, lang, oid in batch:
            end = data.index(b"\n", cursor)
            header = data[cursor:end].split()
            check(header[:2] == [oid, b"blob"], "No se pudo verificar el archivo local.")
            cursor = end + int(header[2]) + 2
            try:
                safe(path)
                body = data[end+1:cursor-1].decode("utf8")
                if "\0" in body or not body.strip():
                    continue
                safe(body, max_len=64000)
                for score, report in _reports(path, lang, body, sha):
                    if (score > rank and _finding_identity(report) not in excluded_findings
                            and (not excluded_assignments or assignment(report) not in excluded_assignments)):
                        rank, best = score, report
                count += 1
            except (ValueError, RecursionError):
                continue
    check(best, "No se encontró una muestra de código legible y segura para esta consulta.")
    try:
        safe(source(repo, sha, best["path"]), max_len=64000)
        best["editable"] = True
    except ValueError:
        best["editable"] = False
    return dict(best, count=count, partial=count < len(entries))


def prepare(room, turn, prompt):
    step = turn["step"]
    peer = room.store.members[turn["lead" if step == 1 else "reviewer"]]["name"]
    message = turn["message"]
    history = room.db.execute(
        "select id,body from events where room=? and (id=? or json_extract(body,'$.consult_for')=?) order by id",
        (room.id, message, message))
    prompt["conversation"] = [dict(id=i, author=e["author"], text=e["text"][:1400])
                              for i, raw in history for e in [json.loads(raw)] if i == message or e.get("member")]
    prompt["reply"] = prompt["conversation"][-1]["id"]
    if "report" not in turn:  # Existing queued consultations may predate the initial inspection.
        state = room.state()[1]
        turn["report"] = inspect(room.root, turn["sha"], withdrawn=state.get("withdrawn", ()))
    report = turn["report"]
    if not turn.get("inspected"):
        coverage = " · muestra parcial" if report.get("partial") else ""
        room.event("Inspección local", f"{turn['sha'][:10]} · {report['count']} archivos{coverage} · "
                   f"{report['path']} · línea {report['line']}\n{report['fact']}",
                   key=f"inspect-{message}", inspection=True, revision=turn["sha"], exit_code=0,
                   path=report["path"], line=report["line"])
        turn["inspected"] = True
    # A strict allowlist keeps future metadata, symbols, paths and source out of the consultation.
    prompt["evidence"] = {k: report[k] for k in ("fact", "goal", "criteria", "line", "language",
                                                 "is_test", "count", "partial") if k in report}
    prompt["revision"] = turn["sha"][:10]
    prompt["role_context"] = prompt.pop("instructions")
    action = (
        f"Explica brevemente el indicio detectado en la inspección local y pide a @{peer} que contraste "
        "un riesgo concreto. Si no hay indicios claros, dile qué convendría aclarar.",
        f"Responde a @{peer} con tu criterio. Indica si se trata de una prueba o de código de aplicación, "
        "qué podría fallar y cómo comprobarlo. Distingue una hipótesis de un fallo demostrado.",
        f"Retoma lo que dijo @{peer}. Propón en primera persona un cambio acotado y cómo comprobarás ambos "
        "criterios. Si falta evidencia, di qué queda por contrastar. El chat mostrará la ruta."
    )[step]
    return ("Escribe en español como en un chat de equipo, sin encabezado, saludo ni Markdown, "
            "en una o dos frases. No repitas el mensaje anterior ni pidas archivos al usuario. "
            "Solo se ha realizado la inspección estática de la evidencia. No afirmes que has modificado "
            "el código, ejecutado pruebas, confirmado un fallo o aprobado una entrega. " + action)


# A provider's prose is not a receipt. Formal decisions and evidence have their
# own validated event types and never go through this conversational channel.
_CLAIM = re.compile(
    r"\b(?:ejecutad[oa]s?|probad[oa]s?|aprobad[oa]s?|rechazad[oa]s?|integrad[oa]s?|fusionad[oa]s?|"
    r"corregid[oa]s?|modificad[oa]s?|compilad[oa]s?|desplegad[oa]s?|implementad[oa]s?|arreglad[oa]s?|"
    r"aplicad[oa]s?|publicad[oa]s?|validad[oa]s?|confirmad[oa]s?|solucionad[oa]s?|subid[oa]s?|"
    r"ejecute|probe|apruebo|aprobe|integre|corregi|modifique|actualice|verifique|compile|aplique|"
    r"implemented|deployed|passed|merged|approved|committed|fixed|tested|ran|pushed)\b"
    r"|\b(?:acabo de|hemos|he|han|ya se|se ha|ya esta) (?:proba|verifica|comproba|h[ae]ch|ejecut|"
    r"actualiz|resuelt|anad|termin|complet|modific|integr|fusion|pasad|revis|correg|valid|aprob|public|subid)"
    r"|\b(?:pruebas?|tests?|suite|compilacion|checks?|build|validacion)\b.{0,60}"
    r"\b(?:pasaron|pasan|paso|pasa|pasad[oa]s?|exitos[oa]s?|superad[oa]s?|correct[oa]s?|ok|"
    r"en verde|sin errores|sin fallos|fallaron|fallo|fallid[oa]s?|completad[oa]s?)\b"
    r"|\b(?:pasaron|superaron|pasan|paso|fallaron|falle|he pasado)\b.{0,30}\b(?:tests?|pruebas?|suite)\b"
    r"|\b(?:list[oa] para integrar|pruebas en verde|se ejecuto|se corrigio|se integro|se aprobo|"
    r"i (?:ran|have run|changed|verified|updated)|all tests pass|git push realizado)\b"
    r"|\b\d+\s*/\s*\d+\s*(?:tests?|pruebas?|ok)\b"
)
_PROPOSED_CHECK = re.compile(r"^(?:comprueba|revisa|contrasta|verifica|valida|prueba)\b", re.IGNORECASE)


def _claims_action(text):
    normalized = unicodedata.normalize("NFKD", text.casefold())
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    normalized = " ".join(re.sub(r"[*_~`]", "", normalized).split())
    return bool(_CLAIM.search(normalized))


def chat_text(room, turn, text):
    """Do not turn a conversational response into an unverified action or verdict."""
    if not _claims_action(text):
        return text
    if turn and turn.get("report"):
        r = turn["report"]
        if turn["step"] == 0:
            peer = room.store.members[turn["reviewer"]]["name"]
            return f"{r['fact']} @{peer}, ¿qué comprobarías antes de tocarlo?"
        if turn["step"] == 1:
            peer = room.store.members[turn["lead"]]["name"]
            return f"@{peer}, revisaría la línea {r['line']}. {r['fact']} ¿Cómo comprobaríamos el caso normal?"
        return f"Propongo {r['criteria'][0].lower()}. También conviene {r['criteria'][1].lower()}."
    parts = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    supported = [part for part in parts if _PROPOSED_CHECK.match(part) and not _claims_action(part)]
    remaining = " ".join(supported)
    return remaining if remaining and not _claims_action(remaining) else (
        "Puedo explicar cómo comprobarlo. Pulsa «Buscar una mejora» para inspeccionar el proyecto."
    )


def participant(turn, step):
    return turn["reviewer" if step == 1 else "lead"]


def entry(turn):
    return dict(mid=participant(turn, turn["step"]), message=turn["message"], consult=turn)


def advance(room, turn):
    if turn["step"] < 2:
        room.d["queue"].insert(0, entry(dict(turn, step=turn["step"]+1)))
    elif turn["report"]["editable"] and room.last_human() == turn["message"]:
        room.d["draft"] = turn
