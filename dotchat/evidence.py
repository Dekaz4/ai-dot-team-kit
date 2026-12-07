"""Bind an inspection to one version and symbol. Never execute a repository's source."""
import ast
from collections import Counter
import hashlib
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import PurePosixPath

from .gitops import check_code, source


FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPE = (*FUNCTION, ast.ClassDef)
MARK = re.compile(r"\b(?:FIXME|TODO)\b")


def is_test_file(path):
    p = PurePosixPath(path.lower())
    return bool({"tests", "test", "spec", "__tests__"}.intersection(p.parts)
                or re.search(r"(^test_|[._](test|spec)\.|tests?\.)", p.name))


def _nodes(tree):
    """Yield a stable qualified name even inside nested classes and functions."""
    stack = [(tree, "")]
    while stack:
        node, name = stack.pop()
        if isinstance(node, SCOPE):
            name = (name + "." if name else "") + node.name
        yield node, name
        stack.extend((child, name) for child in reversed(list(ast.iter_child_nodes(node))))


def _defaults(fn):
    args = fn.args
    positional = args.posonlyargs + args.args
    for key, val in zip(positional[len(positional) - len(args.defaults):] + args.kwonlyargs,
                        args.defaults + args.kw_defaults):
        yield key.arg, val


def _process(node):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"
            and node.func.attr in ("run", "check_output", "check_call", "call"))


def _call_key(node):
    # Ignore the one keyword the fix needs to add; preserve argv, API and all other options.
    call = ast.Call(func=node.func, args=node.args, keywords=[k for k in node.keywords if k.arg != "timeout"])
    return hashlib.sha256(ast.dump(call).encode()).hexdigest()


def _timeout(node):
    return next((k.value for k in node.keywords if k.arg == "timeout"), None)


def _missing_timeout(node):
    value = _timeout(node)
    return (value is None and not any(k.arg is None for k in node.keywords)
            or isinstance(value, ast.Constant) and value.value is None)


def _signal(rule, node, symbol, anchor, score, fact, goal, criteria, **extra):
    return dict(rule=rule, line=node.lineno, end_line=node.end_lineno, symbol=symbol, anchor=anchor,
                score=score, fact=fact, goal=goal, criteria=criteria, **extra)


def signals(lang, code, is_test=False):
    """Local details stay separate from the fixed descriptions shared for consultation."""
    if lang == "Python":
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError, RecursionError):
            return
        calls = {}
        for node, symbol in _nodes(tree):
            if isinstance(node, FUNCTION):
                for param, arg in _defaults(node):
                    if isinstance(arg, (ast.Dict, ast.List, ast.Set)):
                        yield _signal("mutable-default", arg, symbol, param, 100,
                                      "Un parámetro usa un objeto mutable como valor predeterminado.",
                                      "Evitar que dos llamadas compartan el valor predeterminado",
                                      ["Dos llamadas sin argumento tienen estado independiente",
                                       "Se respeta un valor explícito"])
                if not node.name.startswith("_") and not ast.get_docstring(node):
                    yield _signal("docstring", node, symbol, "", 10,
                                  "La función no incluye documentación interna.",
                                  "Documentar entradas, resultado y casos límite de la función",
                                  ["Describir el contrato real y un ejemplo", "Conservar la firma y el comportamiento"])
            if isinstance(node, ast.ExceptHandler) and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                yield _signal("silent-except", node, symbol, ast.dump(node.type) if node.type else "", 60,
                              "Un manejador de excepciones solo contiene pass.",
                              "Comprobar si se está ocultando un fallo",
                              ["Distinguir un error esperado de uno imprevisto",
                               "Mantener el flujo previsto sin exponer datos sensibles"])
            if _process(node):
                key = _call_key(node)
                occurrence = calls.get((symbol, key), 0)
                calls[symbol, key] = occurrence + 1
                if _missing_timeout(node):
                    yield _signal("timeout", node, symbol, key, 85,
                                  ("En una prueba" if is_test else "En el código") +
                                  " hay una llamada síncrona a subprocess sin límite de espera.",
                                  "Limitar la espera del proceso en la prueba" if is_test
                                  else "Limitar la espera del proceso externo",
                                  ["Acotar la llamada señalada con un timeout positivo y comprobar el caso lento",
                                   "Conservar los argumentos, la salida y el código de retorno en el caso normal"],
                                  occurrence=occurrence)
    for line, text in enumerate(code.splitlines(), 1):
        if MARK.search(text):
            yield dict(rule="todo", line=line, end_line=line, symbol="", score=30,
                       anchor=hashlib.sha256(text.strip().encode()).hexdigest(),
                       fact="Hay una marca TODO o FIXME pendiente de contrastar con el comportamiento.",
                       goal="Comprobar el pendiente señalado en el código",
                       criteria=["Reproducir el caso anotado antes de editar", "Comprobar el caso normal y el límite"])
    yield dict(rule="sample", line=1, end_line=1, symbol="", anchor="", score=1,
               fact=f"Muestra de {len(code.splitlines())} líneas de {lang}. Sin indicios concluyentes.",
               goal="Documentar el comportamiento esperado con un caso de ejemplo",
               criteria=["Contrastar el ejemplo con el comportamiento actual", "Mantener las interfaces existentes"])


def _require(ok, detail):
    if not ok:
        raise ValueError(detail)


def _target_calls(tree, r):
    return [node for node, name in _nodes(tree)
            if name == r["symbol"] and _process(node) and _call_key(node) == r["anchor"]]


def _check_process(before, after, report):
    original, updated = _target_calls(before, report), _target_calls(after, report)
    idx = report.get("occurrence", 0)
    _require(len(original) == len(updated) and 0 <= idx < len(original) and _missing_timeout(original[idx]),
             "La llamada original no se puede identificar con sus argumentos y opciones. Revisa el alcance.")
    value = _timeout(updated[idx])
    _require(isinstance(value, ast.Constant) and type(value.value) in (int, float)
             and 0 < value.value <= sys.maxsize and math.isfinite(value.value),
             "La llamada señalada sigue sin un timeout numérico positivo verificable. Usa un valor literal en segundos.")
    def peers(tree):
        return Counter((s, ast.dump(n)) for n, s in _nodes(tree) if isinstance(n, FUNCTION)
                       and s != report["symbol"] and not report["symbol"].startswith(s + ".")
                       and not s.startswith(report["symbol"] + "."))

    # Do not let a correction silently keep reworking another function after a rejection.
    _require(not (peers(before) - peers(after)),
             "También se ha modificado otra prueba o función. Restaura los cambios ajenos al hallazgo.")
    if report.get("is_test"):
        def assertions(tree):
            return Counter(ast.dump(n) for n, s in _nodes(tree) if s == report["symbol"]
                           and (isinstance(n, ast.Assert) or isinstance(n, ast.Call)
                                and isinstance(n.func, ast.Attribute) and n.func.attr.startswith("assert")))

        _require(not (assertions(before) - assertions(after)),
                 "La prueba pierde una comprobación previa. Conserva las aserciones de la función señalada.")
    return f"La llamada señalada conserva sus argumentos y tiene un límite de {value.value} s."


def _function(tree, symbol):
    matches = [n for n, name in _nodes(tree) if isinstance(n, FUNCTION) and name == symbol]
    _require(len(matches) == 1, "No se pudo identificar de forma única la función señalada.")
    return matches[0]


def validate_change(path, base_text, candidate_text, report):
    """Compare with the *initial* source, never just the previous rejected patch."""
    _require(base_text != candidate_text, "La entrega no modifica el archivo.")
    result = check_code(path, candidate_text)
    if not report:
        return result
    _require(report["path"] == path, "El archivo no corresponde al hallazgo de la inspección.")
    rule = report.get("rule")
    _require(rule, "El informe es antiguo. Recupera el hallazgo de la versión original.")
    if rule == "requested-change":
        return result + ". Cambio limitado al archivo solicitado. El cumplimiento requiere revisión independiente."
    if rule == "sample":
        return result
    matching = [f for f in signals(report["language"], base_text, report["is_test"])
                if f["rule"] == rule and f["symbol"] == report["symbol"] and f["anchor"] == report["anchor"]
                and f.get("occurrence") == report.get("occurrence") and f["line"] == report["line"]]
    _require(len(matching) == 1, "El hallazgo no coincide con la versión de partida. Vuelve a inspeccionar.")
    if rule == "todo":
        _require(not any(f["anchor"] == report["anchor"] for f in signals(report["language"], candidate_text)),
                 "El pendiente señalado sigue sin cambios.")
        return result + ". El pendiente cambió. Falta comprobar su comportamiento."
    before, after = ast.parse(base_text), ast.parse(candidate_text)
    if rule == "timeout":
        return result + ". " + _check_process(before, after, report)
    if rule == "silent-except":
        def remaining(code):
            return sum(1 for f in signals("Python", code)
                       if f["rule"] == rule and f["symbol"] == report["symbol"] and f["anchor"] == report["anchor"])
        if report["symbol"]:
            _function(after, report["symbol"])
        _require(remaining(candidate_text) < remaining(base_text), "El manejador señalado sigue ocultando el error.")
        return result + ". Cambió el manejador de excepciones. Falta verificar el flujo."
    previous = _function(before, report["symbol"])
    current = _function(after, report["symbol"])
    if rule == "mutable-default":
        value = dict(_defaults(current)).get(report["anchor"])
        _require(isinstance(value, ast.Constant) and value.value is None,
                 "El parámetro señalado debe conservarse y usar None como valor predeterminado.")
        _require(ast.dump(ast.Module(body=previous.body, type_ignores=[]))
                 != ast.dump(ast.Module(body=current.body, type_ignores=[])),
                 "Falta inicializar el valor dentro de la función.")
        return result + ". El parámetro ya no usa un valor predeterminado mutable."
    _require(rule == "docstring" and (ast.get_docstring(current) or "").strip(),
             "Falta documentar la función señalada.")
    for fn in (previous, current):
        if ast.get_docstring(fn) is not None:
            fn.body.pop(0)
    _require(ast.dump(before) == ast.dump(after), "Se modificó el comportamiento fuera de la documentación.")
    return result + ". Se documentó la función sin modificar el código ejecutable."


def _probe():
    """Exercise only trusted, fixed test fixtures with isolated Python and bounded times."""
    with tempfile.TemporaryDirectory(prefix="dotchat-probe-") as tmp:
        options = dict(cwd=tmp, env={k: v for k, v in os.environ.items()
                                    if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}},
                       capture_output=True, stdin=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        argv = [sys.executable, "-I", "-B", "-S", "-c"]
        try:
            subprocess.run(argv + ["import time; time.sleep(2)"], timeout=0.1, **options)
        except subprocess.TimeoutExpired:
            pass
        else:
            raise ValueError("El control de espera no interrumpió el proceso lento de ensayo.")
        code = 'import sys; sys.stdout.write("ok"); sys.stderr.write(\'{"error":"invalid"}\'); sys.exit(2)'
        normal = subprocess.run(argv + [code], timeout=5, **options)
        _require((normal.returncode, normal.stdout, normal.stderr) == (2, b"ok", b'{"error":"invalid"}'),
                 "La prueba aislada no conservó la salida y el retorno previstos.")


def verify_revision(root, sha, path, report):
    """Read the exact candidate blob. Never run commands, modules or literals from the repository."""
    try:
        head = source(root, sha, path)
        if report:
            base = source(root, report["sha"], path)
            summary = validate_change(path, base, head, report)
        else:
            summary = check_code(path, head)
        tested = bool(report and report["rule"] == "timeout")
        if tested:
            _probe()
            summary += (" Ensayo aislado de subprocess correcto. La espera se interrumpió a 0,1 s y el proceso"
                        " normal devolvió 2 con las dos salidas previstas. No se ejecutó el código del proyecto.")
        else:
            summary += " Solo validación estática. No se ejecutaron pruebas del proyecto."
        return dict(ok=True, summary=summary, tested=tested)
    except (ValueError, SyntaxError, OSError, RecursionError, KeyError, subprocess.SubprocessError) as exc:
        detail = str(exc) if type(exc) is ValueError else "No se pudo completar la comprobación local de esta versión."
        return dict(ok=False, summary=detail, tested=False)
