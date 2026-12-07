"""Version-bound, explicit work requests and their observable progress."""
import re
from pathlib import PurePosixPath
import time
import unicodedata

from dotkit.config import plan_for
from . import teams
from .evidence import is_test_file
from .gitops import ALLOWED_EXTENSIONS, git, source, valid_relpath
from .store import check, safe


_FILE = re.compile(r"(?<![\w./])#?([a-zA-Z0-9_][a-zA-Z0-9_./-]{0,180}\."
                   r"(?:" + "|".join(ALLOWED_EXTENSIONS) + r"))(?=$|[\s,;:!?)\]`'\"]|\.(?:\s|$))", re.I)
_ORDER = re.compile(
    r"^(?:@[\w-]+[:,]?\s+)*(?:(?:pues|ahora|entonces|dekaz|por favor),?\s+)*"
    r"(?:(?:quiero|necesito) que\s+)?"
    r"(?:actualiza|actualizad|modifica|modificad|corrige|corregid|cambia|cambiad|"
    r"edita|editad|implementa|implementad|aplica|aplicad|anade|anadid|quita|quitad|"
    r"elimina|eliminad|deja|dejad|pon|poned|sustituye|sustituid|arregla|arreglad)\b"
)


def _plain(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold())
                   if not unicodedata.combining(c))


def requested(text):
    """Only a direct order naming a file can enter work from ordinary chat."""
    if not isinstance(text, str) or "?" in text or "¿" in text:
        return False
    return bool(_ORDER.match(_plain(text.strip())) and
                (_FILE.search(text) or re.search(r"\breadme\b", text, re.I)))


def _path(room, sha, text):
    files = [p for p in git(room.root, "ls-tree", "-r", "--name-only", "-z", sha).split("\0")
             if p and valid_relpath(p)]
    references = list(dict.fromkeys(m.group(1) for m in _FILE.finditer(text)))
    if not references and re.search(r"\breadme\b", text, re.I):
        choices = [p for p in files if PurePosixPath(p).name.casefold() in
                   {"readme.md", "readme.rst", "readme.txt"}]
        check(len(choices) == 1, "Indica la ruta del README que quieres cambiar, por ejemplo #README.md.")
        return choices[0]
    check(len(references) == 1, "Indica un único archivo versionado para este encargo, por ejemplo #README.md.")
    reference = references[0]
    exact = [p for p in files if p.casefold() == reference.casefold()]
    matches = exact or [p for p in files if PurePosixPath(p).name.casefold() == reference.casefold()]
    check(len(matches) == 1, "No se identifica un archivo versionado único. Indica su ruta relativa completa.")
    return matches[0]


def prepare(room, message, text):
    """Prepare one pinned change. The caller owns authorization and starting work."""
    d = room.d
    check(not any(d.get(k) for k in ("job", "work", "pending", "queue", "blocked", "permission")),
          "Hay otra operación en la sala. Se conserva el encargo actual.")
    status, state = room.state()
    check(not (status["task"] or status["running"] or status["paused"]),
          "Hay una tarea o una pausa en el proyecto. Se conserva el encargo actual.")
    check(message == room.last_human(), "La petición ha cambiado. Consulta el estado antes de continuar.")
    check(not d.get("draft") or d["draft"]["message"] == message,
          "Hay una propuesta pendiente. Se conserva antes de preparar otro encargo.")
    text = safe(text.strip(), max_len=1200)
    text.encode("utf8")
    check("?" not in text and "¿" not in text, "Una pregunta no inicia un encargo. Describe el cambio que hay que aplicar.")
    sha = git(room.root, "rev-parse", "refs/heads/" + status["target"])
    path = _path(room, sha, text)
    objective = " ".join(text.split())
    remainder = _FILE.sub("", text)
    check(len(re.findall(r"\w+", remainder)) >= 2, "Falta describir el cambio solicitado en el archivo.")
    safe(source(room.root, sha, path), max_len=100000)
    suffix = PurePosixPath(path).suffix.casefold()
    language = {".md": "Markdown", ".rst": "reStructuredText", ".txt": "Texto",
                ".py": "Python", ".pyw": "Python", ".json": "JSON"}.get(suffix, "Texto")
    report = dict(rule="requested-change", path=path, sha=sha, language=language,
                  symbol="", anchor="", is_test=is_test_file(path), actionable=True, editable=True,
                  title=objective[:240], fact=objective, goal=objective, line=1, count=1,
                  criteria=["Cumplir el encargo: " + objective,
                            "Conservar el contenido y el comportamiento ajenos al encargo en " + path])
    needs = teams.task_needs(room, report)
    plan = plan_for(state["config"], needs)
    bindings = teams.bindings_for(room, plan)
    lead, reviewer = bindings[plan["execute"][0]], bindings[plan["verify"]]
    check(lead != reviewer, "La revisión requiere otra identidad.")
    draft = dict(message=message, state=status["state_commit"], sha=sha, report=report,
                 candidates=[report], step=2, lead=lead, reviewer=reviewer, needs=needs,
                 execute=True, objective=objective)
    # A new explicit task can follow an idle conversation whose time window expired.
    # Preserve its accounted calls and reserved output, as in the ordinary chat path.
    if d.get("began") and time.time() >= d["began"] + d["limits"]["seconds"]:
        d["began"] = time.time()
    d["draft"] = draft
    room.save()
    return draft


def status(room, status=None):
    """Describe recorded work only; membership or prose never counts as execution."""
    status = status or room.status()
    d, w, job = room.d, room.d.get("work") or {}, room.d.get("job") or {}
    task = status.get("task") or {}
    draft = d.get("draft") or {}
    result = dict(estado="libre", responsable="", siguiente_accion="Esperar un encargo concreto.",
                  cambio=task.get("head", ""), bloqueo="",
                  objetivo=task.get("title") or draft.get("objective", ""))
    if task:
        result["id"] = task["id"]
        mid = w.get("bindings", {}).get(task.get("owner"))
        result["responsable"] = room.store.members.get(mid, {}).get("name", "Dekaz")
        if task.get("phase") in {"define", "close"}:
            result["responsable"] = "Dekaz"
        result.update(estado={"define": "definición", "execute": "ejecución", "verify": "revisión",
                              "close": "integración"}.get(task.get("phase"), "en curso"),
                      siguiente_accion={"define": "Confirmar criterios y asignar la ejecución.",
                                        "execute": "Preparar el cambio en la rama de trabajo.",
                                        "verify": "Revisar de forma independiente la versión entregada.",
                                        "close": "Comprobar e integrar la versión aprobada."}.get(task.get("phase"), "Consultar el turno."))
    elif draft:
        result.update(estado="preparada", responsable="Dekaz", cambio=draft.get("sha", ""),
                      siguiente_accion="Iniciar el encargo preparado.")
    elif status.get("last_closure"):
        closure = status["last_closure"]
        result.update(estado="integrada", responsable="Dekaz", cambio=closure.get("approved", ""),
                      siguiente_accion="Tarea cerrada; esperar el siguiente encargo.")
        completed = room.db.execute(
            "select json_extract(body,'$.task'), json_extract(body,'$.completed_for') from events "
            "where room=? and json_extract(body,'$.revision')=? and json_extract(body,'$.task') is not null "
            "and json_extract(body,'$.completed_for') is not null order by id desc limit 1",
            (room.id, closure.get("approved", ""))).fetchone()
        if completed:
            result["id"] = completed[0]
            request = room.db.execute("select json_extract(body,'$.text') from events where room=? and id=?",
                                      (room.id, completed[1])).fetchone()
            if request:
                result["objetivo"] = " ".join(request[0].split())[:1200]
    if job.get("state") == "calling":
        if not task:
            result["estado"] = "consulta"
        result["responsable"] = room.store.members.get(job.get("mid"), {}).get("name", "")
        result["siguiente_accion"] = "Esperar la respuesta del responsable y continuar con el siguiente turno."
    reason = (w.get("review_stop") or w.get("halt") or w.get("impact_reason")
              or job.get("error") or (status.get("paused") or {}).get("reason", ""))
    if not task and not draft:
        blocked = next((e for e in reversed(room.events(32)) if e.get("blocked_task")
                        and e.get("failed_for") == room.last_human()), None)
        if blocked:
            reason = blocked["text"]
            result.update(responsable="Dekaz", cambio="", objetivo="")
            result.pop("id", None)
            request = room.db.execute("select json_extract(body,'$.text') from events where room=? and id=?",
                                      (room.id, room.last_human())).fetchone()
            if request:
                result["objetivo"] = " ".join(request[0].split())[:1200]
    if d.get("permission"):
        reason = d["permission"].get("detail", "Falta autorización para compartir el archivo.")
    elif d.get("pending"):
        reason = "Hay una operación pendiente de recuperar; no se repetirá automáticamente."
    if reason or d.get("blocked") or status.get("paused") or job.get("state") in {"error", "unknown", "stopped"}:
        result.update(estado="bloqueada", bloqueo=reason or "La sala está en pausa.",
                      siguiente_accion="Resolver el bloqueo indicado antes de continuar.")
    elif task and w.get("auto") is False:
        result.update(estado="detenida", siguiente_accion="Revisar el turno conservado antes de reanudar.")
    return result
