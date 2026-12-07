"""One supervised, read-only consultation shared by all rooms and connectors."""
import ast
import json
from pathlib import PurePosixPath
import re

from dotkit.config import plan_for
from dotkit.inspection import _git, _LANG, _SENSITIVE, _SKIP
from .gitops import git, source
from .store import check, safe


def requested(text):
    text = " ".join(text.casefold().strip(" ¿¡.!?").split())
    return bool(re.fullmatch(
        r"(?:dekaz,? )?(?:por favor,? )?(?:puedes? |quiero que |vamos a )?(?:"
        r"(?:sigue |contin[uú]a )?(?:mejorando|mejora|mejorar|mejores|mejorad|mej[oó]ralo)"
        r"(?: esto| (?:el |este |mi )?(?:proyecto|c[oó]digo|repo(?:sitorio)?|chat|programa|app))?"
        r"|(?:busca|prop[oó]n(?:me)?|prepara|sugiere|buscad|dame) (?:la |una |otra |alguna )?(?:siguiente |primera )?mejoras?"
        r"(?: (?:para|en) (?:este |el |mi )?proyecto)?"
        r"|(?:analiza|revisa|revisad|analizar|revisar) (?:este |el |mi )?(?:proyecto|c[oó]digo|repo(?:sitorio)?)"
        r"(?:, elige el equipo adecuado)?"
        r"(?: (?:y |para )(?:busca|prepara|prop[oó]n|buscar|proponer) (?:una |la primera )?mejoras?)?)"
        r"(?:,? por favor)?", text))


def team(room, message):
    status, state = room.state()
    check(not status["paused"], "Proyecto en pausa.")
    check(not status["task"], "Ya hay una mejora activa. Consulta el turno en Estado y versiones.")
    config = state["config"]
    plan = plan_for(config, config["brief"]["task_needs"])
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
                sha=git(room.root, "rev-parse", "refs/heads/" + status["target"]))


def validate(room, turn, status):
    check(turn["state"] == status["state_commit"] and not status["task"] and not status["paused"]
          and turn["sha"] == git(room.root, "rev-parse", "refs/heads/" + status["target"]),
          "Cambió la versión o el estado del proyecto. Pide una nueva revisión.")
    check(all(turn[k] in room.d["members"] for k in ("lead", "reviewer")), "El equipo ha cambiado.")


def findings(lang, code):
    """Yield ranked, fixed descriptions only. No source literals or names leave the PC."""
    if lang == "Python":
        try:
            tree = ast.parse(code)
        except (ValueError, SyntaxError, RecursionError):
            return
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for arg in node.args.defaults + node.args.kw_defaults:
                    if isinstance(arg, (ast.Dict, ast.List, ast.Set)):
                        yield (100, arg.lineno, "Un parámetro usa un objeto mutable como valor predeterminado.",
                               "Evitar que dos llamadas compartan el valor predeterminado",
                               ["Dos llamadas sin argumento tienen estado independiente", "Se respeta un valor explícito"])
                if not node.name.startswith("_") and not ast.get_docstring(node):
                    yield (10, node.lineno, "La función no incluye documentación interna.",
                           "Documentar entradas, resultado y casos límite de la función",
                           ["Describir el contrato real y un ejemplo", "Conservar la firma y el comportamiento"])
            if isinstance(node, ast.ExceptHandler) and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                yield (60, node.lineno, "Un manejador de excepciones solo contiene pass.",
                       "Distinguir errores esperados de fallos inesperados",
                       ["Probar el error previsto sin perder el flujo normal", "Hacer observable el fallo imprevisto sin datos sensibles"])
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                base = node.func.value
                if (isinstance(base, ast.Name) and base.id == "subprocess"
                        and node.func.attr in ("run", "check_output", "check_call", "call")
                        and all(k.arg not in ("timeout", None) for k in node.keywords)):
                    yield (85, node.lineno, "Una llamada síncrona a subprocess no especifica timeout.",
                           "Limitar la espera del proceso externo",
                           ["Comprobar que un proceso lento termina con un aviso claro", "Conservar la salida y el código de retorno normales"])
    for i, line in enumerate(code.splitlines(), 1):
        if re.search(r"\b(?:FIXME|TODO)\b", line):
            yield (30, i, "Hay una marca TODO o FIXME que conviene contrastar con el comportamiento.",
                   "Comprobar y resolver el pendiente señalado en el código",
                   ["Reproducir el caso anotado antes de editar", "Comprobar el caso normal y el límite afectado"])
    yield (1, 1, f"Muestra de {len(code.splitlines())} líneas de {lang}. Sin indicios concluyentes en las reglas locales.",
           "Documentar el comportamiento esperado con un caso de ejemplo",
           ["Contrastar el ejemplo con el comportamiento actual", "Mantener las interfaces existentes"])


def inspect(repo, sha):
    entries = []
    for row in _git(repo, "ls-tree", "-rlz", sha).split(b"\0"):
        if not row.startswith(b"100644 blob "):
            continue
        header, raw = row.split(b"\t", 1)
        _, _, oid, size = header.split()
        path = raw.decode("utf8", "replace")
        file = PurePosixPath(path)
        lang = _LANG.get(file.suffix.lower()[1:])
        if (not lang or not 0 < int(size) <= 64000 or _SENSITIVE.search(path)
                or any(part.startswith(".") or part in _SKIP for part in file.parts)
                or not path.isprintable() or len(path) > 200):
            continue
        test = any(p.lower().startswith(("test", "spec")) for p in file.parts)
        entries.append((test, int(size) > 12000, path, lang, oid))
    entries = sorted(entries)[:32]
    check(entries, "No hay código versionado apto para la inspección local. Revisa el alcance del proyecto.")
    data = _git(repo, "cat-file", "--batch", data=b"".join(row[-1] + b"\n" for row in entries))
    best, rank, cursor, count = None, -1, 0, 0
    for test, _, path, lang, oid in entries:
        end = data.index(b"\n", cursor)
        header = data[cursor:end].split()
        check(header[:2] == [oid, b"blob"], "No se pudo verificar el archivo local.")
        cursor = end + int(header[2]) + 2
        try:
            safe(path)
            body = data[end+1:cursor-1].decode("utf8")
            if "\0" in body or not body.strip():
                continue
            for start in range(0, len(body), 23000):
                safe(body[start:start+23000])
        except ValueError:
            continue
        count += 1
        for score, line, fact, title, criteria in findings(lang, body):
            score -= 20 if test else 0
            if score > rank:
                rank = score
                best = dict(path=path, language=lang, line=line, fact=fact, title=title, criteria=criteria)
    check(best, "No se encontró una muestra de código legible y segura para esta consulta.")
    try:
        safe(source(repo, sha, best["path"]))
        best["editable"] = True
    except ValueError:
        best["editable"] = False
    return dict(best, count=count)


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
    if step == 1 and "report" not in turn:
        report = turn["report"] = inspect(room.root, turn["sha"])
        room.event("Inspección local", f"{turn['sha'][:10]} · {report['count']} archivos · "
                   f"{report['path']} · línea {report['line']}\n{report['fact']}",
                   key=f"inspect-{message}", inspection=True, revision=turn["sha"], exit_code=0)
    if step:
        prompt["evidence"] = {k: v for k, v in turn["report"].items() if k not in ("path", "editable")}
    prompt["revision"] = turn["sha"][:10]
    prompt["role_context"] = prompt.pop("instructions")
    action = (
        f"Dirígete a @{peer} y pídele en una sola frase que revise el código versionado y proponga una mejora verificable.",
        f"Responde a @{peer} con el hallazgo de la inspección local, su línea, un riesgo y una prueba concreta. "
        "Limítate a la evidencia. Distingue una hipótesis de un fallo demostrado.",
        f"Resume la propuesta de @{peer} para el usuario con el objetivo y los dos criterios de la evidencia. "
        "El chat mostrará la ruta local. No des instrucciones de interfaz."
    )[step]
    return ("Escribe solo tu intervención en español, sin Markdown, en menos de 80 palabras. "
            "No pidas archivos ni datos al usuario. No inventes rutas, ejecuciones, pruebas o cambios. "
            "El proyecto vinculado ya está disponible para la inspección local de solo lectura. " + action)


def entry(turn):
    mid = turn["reviewer" if turn["step"] == 1 else "lead"]
    return dict(mid=mid, message=turn["message"], consult=turn)


def advance(room, turn):
    if turn["step"] < 2:
        room.d["queue"].insert(0, entry(dict(turn, step=turn["step"]+1)))
    elif turn["report"]["editable"] and room.last_human() == turn["message"]:
        room.d["draft"] = turn
