"""Inspect a pinned tree and compare a bounded group of findings in one consultation."""
import ast
from collections import Counter, defaultdict, deque
from io import StringIO
import json
from pathlib import PurePosixPath
import re
import subprocess
import tokenize
import unicodedata

from dotkit.config import plan_for
from dotkit.engine import assignment
from dotkit.inspection import _git, _LANG, _SENSITIVE, _SKIP
from .evidence import is_test_file, signals, validate_change
from .gitops import git, source, valid_relpath
from .store import check, safe

_DOCS = {"md": "Markdown", "rst": "reStructuredText", "txt": "Texto"}
_AREAS = {"mutable-default": "Estado compartido", "timeout": "Procesos", "silent-except": "Gestión de errores",
          "docstring": "Documentación", "todo": "Pendientes", "sample": "Exploración",
          "blocking-async": "Concurrencia", "network-timeout": "Conexiones", "query-loop": "Base de datos",
          "async-foreach": "Concurrencia", "repeated-scan": "Rendimiento"}
_MAX_OPTIONS = 4


class NoInspection(ValueError):
    """The committed tree has no inspectable sample."""


def delegation_requested(text):
    """A search can be delegated by preference. Questions and inspections stay read-only."""
    if "?" in text or "¿" in text:
        return False
    query = " ".join(text.casefold().strip(" ¡.!").split())
    return bool(re.fullmatch(
        r"(?:dekaz,? )?(?:por favor,? )?(?:busca|buscad|encuentra|prop[oó]n(?:me)?|proponed|"
        r"(?:quiero|necesito) que (?:busques|propongas)) "
        r"(?:(?:la |las |una |unas |otra |otras |alguna |algunas |varias |nuevas? |m[aá]s )?"
        r"(?:siguientes? |primeras? )?mejoras?)(?: (?:para|en) (?:este |el |mi )?"
        r"(?:proyecto|c[oó]digo|repo(?:sitorio)?|chat|app))?(?:,? por favor)?", query))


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


def _plain(text):
    query = unicodedata.normalize("NFKD", text.casefold())
    query = "".join(c for c in query if not unicodedata.combining(c))
    return " ".join(query.strip(" ¿¡.!?").split())


_PROJECT = (r"(?:(?:el|este|mi|nuestro|tu) )?(?:propio )?(?:proyecto|codigo|repo(?:sitorio)?)"
            r"(?: (?:actual|local|vinculado|de esta sala|del chat|completo|entero))?")
_REVIEW_VERB = r"(?:(?:revis|analiz|inspeccion|examin|comprueb|comprob|mir)(?:a|as|ad|ar|es|eis|en)|analices|analiceis)"
_DIRECT_REVIEW = re.compile(
    r"(?:(?:pero|pues|entonces|dekaz|por favor|ahora|solo|a ver),? )*"
    r"(?:(?:(?:me |lo )?(?:puedes|podeis|podrias|podriais|tienes que|teneis que|debes|hay que|"
    r"quiero que|necesito que|te pido que|lo que tienes que hacer es) )?(?:tu )?"
    + _REVIEW_VERB + r"(?:me)? (?:tu )?(?:a fondo |todo )?" + _PROJECT
    + r"|" + _PROJECT + r" (?:lo )?(?:tienes que|teneis que|debes|hay que) (?:revisar|analizar|inspeccionar)"
    r"|(?:haz|haced|hazme) (?:una? )?(?:revision|analisis|inspeccion) (?:de |del )" + _PROJECT + r")"
    r"(?: tu)?(?: ahora| a fondo|,? por fa(?:vor)?| sin (?:hacer cambios|modificar nada|tocar nada)|"
    r" y (?:dime|dinos|decirme) que (?:ves|mejorarias|encuentras|cambiarias)|"
    r" cuando te lo (?:digo|pida|pido)(?:,? no cuando [^?!.]{1,80})?)?"
)
_CLARIFICATION = re.compile(
    r"(?:eso|eso mismo|haz esa revision|(?:revis|analiz|inspeccion)alo(?: tu)?(?: ahora)?|"
    r"(?:es sobre |hablo de |me refiero a |me refiero al |es )?" + _PROJECT + r")"
)
_ACCESS_REQUEST = re.compile(
    r"\b(?:no (?:tengo|tenemos|dispongo de) acceso|no (?:puedo|podemos) (?:ver|acceder|inspeccionar|leer|revisar)|"
    r"adjunta(?:s|me)?|comparte(?:s|me)?|enviame|sube|pega|habilita el acceso|abre el menu)\b"
)


def _review_query(text):
    # Mention validation and recipient selection still belong to the supervisor.
    return re.sub(r"^(?:@[\w-]+[:,]?\s+)+", "", _plain(text)).lstrip("¿¡")


def _about_access(query):
    return bool(_ACCESS_REQUEST.search(query) and
                re.search(r"\b(?:repo(?:sitorio)?|proyecto|archivos?|codigo|revisar sin hacer cambios)\b", query))


def conversation_request(room, text, reply=None, *, before=None):
    """Short follow-ups only refer to an unresolved review in this room."""
    if not reply and requested(text):
        return True
    query = _review_query(text)
    if reply and _DIRECT_REVIEW.fullmatch(query):
        return True
    if not _CLARIFICATION.fullmatch(query):
        return False
    recent = [e for e in room.events(12) if before is None or e["id"] < before]
    last = next((e for e in reversed(recent)
                 if e.get("member") or e.get("human") or e.get("inspection") or e.get("personal_dot")), {})
    if not last.get("member") or last.get("consult_for") or (reply and reply != last["id"]):
        return False
    suggestion = _plain(last["text"])
    return bool(_about_access(suggestion) or re.search(
        r"\b(?:revisar sin hacer cambios|revisa el proyecto|(?:que |puedo )(?:revise|revisar|analizar) "
        + _PROJECT + r")\b", suggestion))


def requested(text):
    if execute_requested(text) or verification_requested(text) or delegation_requested(text):
        return True
    if _DIRECT_REVIEW.fullmatch(_review_query(text)):
        return True
    text = " ".join(text.casefold().strip(" ¿¡.!?").split())
    if text in ("solo analiza", "sólo analiza", "solo revisa", "sólo revisa"):
        return True
    if text.startswith("puedes buscar "):
        return delegation_requested("busca " + text[len("puedes buscar "):])
    return bool(re.fullmatch(
        r"(?:dekaz,? )?(?:por favor,? )?(?:puedes? |quiero que |vamos a )?(?:"
        r"(?:sigue |contin[uú]a )?(?:mejorando|mejora|mejorar|mejores|mejorad|mej[oó]ralo)"
        r"(?: esto| (?:el |este |mi )?(?:proyecto|c[oó]digo|repo(?:sitorio)?|chat|programa|app))?"
        r"|qu[eé] (?:mejorar[ií]as|mejorar[ií]ais|mejoras? (?:har[ií]as|har[ií]ais|propones))"
        r"(?: (?:en )?(?:el |este |mi )?(?:proyecto|c[oó]digo|chat|repo(?:sitorio)?))?"
        r"|(?:busca|prop[oó]n(?:me)?|prepara|sugiere|buscad|dame) (?:la |una |otra |alguna )?(?:siguiente |primera )?mejoras?"
        r"(?: (?:para|en) (?:este |el |mi )?proyecto)?"
        r"|(?:s[oó]lo )?(?:analiza|revisa|revisad|analizar|revisar) (?:este |el |mi )?(?:proyecto|c[oó]digo|repo(?:sitorio)?)"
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
    try:
        candidates = inspect_candidates(room.root, sha, include_docs="docs" in config["brief"]["needs"], fallback_docs=True,
                                        withdrawn=state.get("withdrawn", ()), history=state.get("history", ()))
    except NoInspection as exc:
        room.event("Inspección local", str(exc), inspection=True, revision=sha, completed_for=message)
        return None
    report = candidates[0]
    turn = dict(message=message, step=0, state=status["state_commit"], sha=sha, report=report, candidates=candidates)
    # The local result is useful even if a profile, credential or round allowance is missing.
    if report["rule"] == "sample":
        _record_inspection(room, turn, sample_only=True)
        return None
    _record_inspection(room, turn)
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
    return dict(turn, lead=lead, reviewer=reviewer, needs=needs)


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


_REVIEW = {
    "blocking-async": (96, "Una función asíncrona llama directamente a una operación síncrona que puede bloquearla.",
                       "Evitar bloqueos del bucle de eventos", "Medir la latencia con dos tareas concurrentes"),
    "network-timeout": (88, "Una petición de red no declara un plazo de espera local.",
                        "Comprobar cómo se limita la espera de red", "Simular un servidor lento y comprobar el límite efectivo"),
    "query-loop": (78, "Un bucle ejecuta una consulta SQL en cada iteración que alcanza la llamada.",
                   "Medir si conviene agrupar consultas", "Comparar consultas y tiempos con lotes de dos tamaños"),
    "repeated-scan": (76, "Dentro del bucle se vuelve a recorrer la misma colección.",
                      "Reducir recorridos repetidos al crecer los datos", "Medir el coste con el doble de elementos"),
    "async-foreach": (82, "Hay una llamada a forEach con una función asíncrona.",
                      "Comprobar si el llamador necesita esperar al lote", "Simular un rechazo y una finalización tardía"),
}


def _review_signals(lang, body):
    """Discussion only. Never prescribe a patch from an unverified performance hypothesis."""
    if lang in {"JavaScript", "JSX", "TypeScript", "TSX"}:
        for line, text in enumerate(body.splitlines(), 1):
            if re.match(r"^\s*[\w$.]+\.forEach\s*\(\s*async\b", text):
                yield "async-foreach", line
    if lang != "Python":
        return
    try:
        stack = [(ast.parse(body), False, ())]
    except (SyntaxError, ValueError, RecursionError):
        return
    while stack:
        node, asynchronous, loops = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            asynchronous, loops = isinstance(node, ast.AsyncFunctionDef), ()
        if (isinstance(node, (ast.For, ast.comprehension)) and isinstance(node.iter, ast.Name)
                and node.iter.id in loops):
            yield "repeated-scan", node.iter.lineno
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            module = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
            method = node.func.attr
            request = (module == "requests" and method in {"get", "put", "post", "delete", "request", "patch", "head"}
                       or method == "urlopen" and isinstance(node.func.value, ast.Attribute)
                       and node.func.value.attr == "request" and isinstance(node.func.value.value, ast.Name)
                       and node.func.value.value.id == "urllib")
            if asynchronous and (request or module == "time" and method == "sleep"
                                 or module == "subprocess" and method in {"run", "call", "check_call", "check_output"}):
                yield "blocking-async", node.lineno
            elif request and not any(k.arg in (None, "timeout") for k in node.keywords) and len(node.args) < 3:
                yield "network-timeout", node.lineno
            elif loops and method == "execute" and node.args and isinstance(node.args[0], ast.Constant) and re.match(
                    r"(?i)^\s*SELECT\b", str(node.args[0].value)):
                yield "query-loop", node.lineno
        loop_body = set(node.body) if isinstance(node, (ast.For, ast.AsyncFor, ast.While)) else ()
        iterator = getattr(getattr(node, "iter", None), "id", None)
        for child in reversed(list(ast.iter_child_nodes(node))):
            stack.append((child, asynchronous, loops + (iterator,) if child in loop_body else loops))


def _proposals(path, lang, body, sha):
    comments = None
    for rank, report in _reports(path, lang, body, sha):
        if report["rule"] == "todo" and lang == "Python":
            # A marker inside a regular expression or sample string isn't a pending task.
            if comments is None:
                try:
                    comments = {t.start[0] for t in tokenize.generate_tokens(StringIO(body).readline)
                                if t.type == tokenize.COMMENT and re.search(r"\b(?:TODO|FIXME)\b", t.string)}
                except (tokenize.TokenError, IndentationError):
                    comments = set()
            if report["line"] not in comments:
                continue
        if report["rule"] == "silent-except" and report["anchor"] in ("", "Name(id='Exception', ctx=Load())"):
            rank += 16
        yield rank, report
    if is_test_file(path):
        return
    for rule, line in _review_signals(lang, body):
        score, fact, goal, verification = _REVIEW[rule]
        yield score, dict(rule=rule, fact=fact, goal=goal, title=f"{goal} · línea {line}", line=line,
                          path=path, language=lang, sha=sha, symbol="", is_test=False, actionable=False,
                          criteria=[verification, "Contrastar la hipótesis antes de diseñar el cambio"])


def _recent_timeouts(repo, history):
    """Favor another module after recent fixes to a test harness, without excluding regressions."""
    recent = Counter()
    for task in history[-3:]:
        if not task["title"].startswith("Limitar la espera del proceso"):
            continue
        try:
            paths = git(repo, "diff", "--name-only", "-z", "--no-ext-diff", task["base"], task["head"], raw=True)
            recent.update(p for p in paths.decode("utf8").split("\0") if p and is_test_file(p))
        except (ValueError, OSError, subprocess.SubprocessError):
            continue
    return recent


def inspect_candidates(repo, sha, *, include_docs=False, fallback_docs=False, withdrawn=(), history=()):
    excluded_assignments = {assignment(task) for task in withdrawn}
    excluded_findings = _withdrawn_findings(repo, withdrawn)
    recent = _recent_timeouts(repo, history)
    modules, docs = defaultdict(deque), defaultdict(deque)
    for row in _git(repo, "ls-tree", "-rlz", sha).split(b"\0"):
        if not row.startswith((b"100644 blob ", b"100755 blob ")):
            continue
        header, raw = row.split(b"\t", 1)
        _, _, oid, size = header.split()
        path = raw.decode("utf8", "replace")
        file = PurePosixPath(path)
        suffix = file.suffix.lower()[1:]
        lang = _LANG.get(suffix) or ((include_docs or fallback_docs) and _DOCS.get(suffix))
        if (not lang or not 0 < int(size) <= 64000 or _SENSITIVE.search(path)
                or any(part.startswith(".") or part in _SKIP for part in file.parts)
                or not path.isprintable() or len(path) > 200):
            continue
        collection = docs if lang in _DOCS.values() and not include_docs else modules
        collection[file.parts[:-1][:2]].append((path, lang, oid))
    if not modules:
        modules = docs
    if not modules:
        raise NoInspection("No hay código ni documentación de texto que se puedan revisar en esta versión de Git.")
    # Visit distinct modules before exhausting one large directory.
    pending = deque(modules.values())
    entries, groups, count = [], {}, 0
    while pending and len(entries) < 256:
        group = pending.popleft()
        entries.append(group.popleft())
        if group:
            pending.append(group)
    for offset in range(0, len(entries), 32):
        batch = entries[offset:offset + 32]
        data = _git(repo, "cat-file", "--batch", data=b"".join(row[-1] + b"\n" for row in batch))
        cursor = 0
        for path, lang, oid in batch:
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
                editable = valid_relpath(path)
                for score, report in _proposals(path, lang, body, sha):
                    if (_finding_identity(report) in excluded_findings
                            or excluded_assignments and assignment(report) in excluded_assignments):
                        continue
                    rule = report["rule"]
                    key = (rule, report["is_test"])
                    report.update(area=_AREAS[rule], editable=editable and rule not in _REVIEW,
                                  priority="high" if score >= 80 else "medium" if score >= 45 else "low")
                    # Prefer an equivalent finding outside the files just addressed.
                    rank = score - (30 * recent[path] if rule == "timeout" else 0)
                    previous = groups.get(key)
                    if not previous or (report["editable"], rank) > (previous[1]["editable"], previous[0]):
                        report["occurrences"] = previous[1]["occurrences"] + 1 if previous else 1
                        groups[key] = rank, report
                    else:
                        previous[1]["occurrences"] += 1
                count += 1
            except (ValueError, RecursionError):
                continue
    if not groups:
        raise NoInspection("La revisión local no encontró archivos de texto utilizables. Se excluyen archivos vacíos, "
                           "binarios, contenido no legible y archivos que puedan contener credenciales.")
    ranked = [report for _, report in sorted(groups.values(), key=lambda pair: -pair[0])]
    options = [r for r in ranked if r["rule"] != "sample" and not (r["is_test"] and r["rule"] == "docstring")]
    if not options:
        options = ranked[:1]
    primary = next((r for r in options if r["actionable"] and r["editable"] and r["rule"] != "docstring"), options[0])
    if primary["editable"]:
        # The editor is stricter than the scanner. Preserve a readable inspection
        # if its independent access to the versioned source fails.
        try:
            safe(source(repo, sha, primary["path"]), max_len=64000)
        except (ValueError, OSError, subprocess.SubprocessError):
            primary["editable"] = False
    options = [primary] + [r for r in options if r is not primary]
    seen, distinct, rest = set(), [], []
    for report in options:
        (rest if report["rule"] in seen else distinct).append(report)
        seen.add(report["rule"])
    return [dict(r, count=count, partial=bool(pending) or count < len(entries))
            for r in (distinct + rest)[:_MAX_OPTIONS]]


def inspect(repo, sha, *, include_docs=False, withdrawn=()):
    return inspect_candidates(repo, sha, include_docs=include_docs, withdrawn=withdrawn)[0]


def _shortlist(turn):
    """Keep the local evidence visible in chat, separate from what providers receive."""
    options = turn.get("candidates") or [turn["report"]]
    lines = []
    for index, item in enumerate(options, 1):
        priority = {"high": "alta", "medium": "media", "low": "baja"}.get(item.get("priority"))
        count = item.get("occurrences", 1)
        label = f" · prioridad {priority}" if priority else ""
        if count > 1 and item.get("rule") != "sample":
            label += f" · {count} casos similares"
        lines.append(f"{index}. {item['goal']}{label}\n{item['path']} · línea {item['line']}")
    return "\n".join(lines)


def _record_inspection(room, turn, *, sample_only=False):
    if turn.get("inspected"):
        return
    report = turn["report"]
    coverage = " · muestra parcial" if report.get("partial") else ""
    if sample_only:
        title = "Revisión de documentación" if report["language"] in _DOCS.values() else "Revisión local"
        count = report["count"]
        details = f"{count} archivo{'s' if count != 1 else ''} leído{'s' if count != 1 else ''}{coverage}."
        room.event("Inspección local", f"{title} · {turn['sha'][:10]}\n{details} "
                   "La inspección automática no encontró una corrección verificable. Puedes indicar qué aspecto quieres revisar.",
                   key=f"inspect-{turn['message']}-{turn['sha']}", inspection=True, revision=turn["sha"],
                   path=report["path"], completed_for=turn["message"])
        turn["inspected"] = True
        return
    visible = ("goal", "area", "path", "line", "priority", "occurrences", "actionable", "editable")
    options = [{k: r[k] for k in visible if k in r} for r in turn.get("candidates", ())]
    room.event("Inspección local", f"{turn['sha'][:10]} · {report['count']} archivos{coverage}\n" + _shortlist(turn),
               key=f"inspect-{turn['message']}-{turn['sha']}", inspection=True, revision=turn["sha"], exit_code=0,
               path=report["path"], line=report["line"], options=options)
    turn["inspected"] = True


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
        turn["candidates"] = inspect_candidates(room.root, turn["sha"], withdrawn=state.get("withdrawn", ()),
                                                history=state.get("history", ()))
        turn["report"] = turn["candidates"][0]
    report = turn["report"]
    _record_inspection(room, turn)
    # A strict allowlist keeps future metadata, symbols, paths and source out of the consultation.
    fields = ("fact", "goal", "language", "is_test", "priority", "occurrences", "actionable")
    prompt["evidence"] = {k: report[k] for k in (*fields, "criteria", "line", "count", "partial") if k in report}
    options = turn.get("candidates", [])[1:_MAX_OPTIONS]
    if options:
        prompt["alternatives"] = [dict(number=i, **{k: item[k] for k in fields if k in item})
                                  for i, item in enumerate(options, 2)]
    prompt["revision"] = turn["sha"][:10]
    prompt["role_context"] = prompt.pop("instructions")
    if step == 0:
        action = (("Compara la opción 1 de evidence con la alternativa de mayor impacto. Explica qué priorizarías y por qué. "
                   if options else "Explica el indicio principal sin inventar alternativas. ")
                  + f"Pide a @{peer} que contraste un riesgo concreto.")
    elif step == 1:
        action = (f"Responde a @{peer} con criterio independiente. "
                  + ("Contrasta su prioridad con otra opción. " if options else "")
                  + "Distingue prueba y aplicación, indica el riesgo y cómo comprobarlo. Solo si falta evidencia esencial "
                  "o hay un riesgo concreto que impide ejecutar la opción 1, empieza por [REVISAR] y explica el motivo. "
                  "Tu opinión técnica no autoriza ninguna acción.")
    elif turn.get("review_block"):
        action = f"Recoge la objeción de @{peer}. Indica cómo despejarla antes de editar y qué otra línea conviene estudiar."
    else:
        action = (f"Retoma el argumento de @{peer}. Explica cómo comprobar los dos criterios de la opción 1. "
                  + ("Señala qué alternativa investigar después y por qué. " if options else "")
                  + "Si falta evidencia, di qué queda por contrastar. El chat mostrará la ruta.")
    return ("Escribe en español como en un chat de equipo, sin encabezado, saludo ni Markdown, "
            "en dos o tres frases. No repitas el mensaje anterior ni pidas archivos al usuario. "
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
    missing = _about_access(_plain(text))
    if not _claims_action(text) and not missing:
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
    if missing:
        return "El proyecto ya está vinculado a esta sala. Pídeme «revisa el proyecto» y consultaré su versión de Git."
    parts = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    supported = [part for part in parts if _PROPOSED_CHECK.match(part) and not _claims_action(part)]
    remaining = " ".join(supported)
    return remaining if remaining and not _claims_action(remaining) else (
        "Aún no puedo confirmar ese resultado. Puedes pedirme «revisa el proyecto» en este chat."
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
