"""Classify the reviewed Git delta, independently of the model's description."""
import ast
import re
import subprocess

from . import evidence
from .gitops import git, source


# Match components of paths and qualified symbols, including snake/camel case names.
_SENSITIVE = re.compile(
    r"\b(?:auth\w*|oauth\w*|login|logout|acl|rbac|permissions?|privileges?|security|crypto\w*|"
    r"encrypt\w*|decrypt\w*|passwords?|secrets?|credentials?|tokens?|certificates?|sessions?|"
    r"migrat\w*|schema\w*|databases?|db|sql\w*|payments?|billing|deploy\w*|polic(?:y|ies))\b", re.I
)
_DIRECTIVE = re.compile(r"(?im)^[+-].*#\s*(?:.*?coding[:=]|noqa|nosec|pragma:|type:|pylint:|ruff:|!)")
_TEST_ARGS = ast.dump(ast.parse("def test(self): pass").body[0].args)
_DOCUMENT_POLICIES = {"agents", "dekaz", "skill", "claude", "gemini", "instructions", "policy",
                      "policies", "security", "license", "contributing", "code_of_conduct", "chat"}


def _requested_document(task, work, changed):
    """Only a small, reviewed prose delta can close an explicit request automatically."""
    path = work["path"]
    parts = path.casefold().split("/")
    stem, _, suffix = parts[-1].rpartition(".")
    if suffix not in {"md", "rst", "txt"} or stem in _DOCUMENT_POLICIES or any(
            part in _DOCUMENT_POLICIES for part in parts[:-1]):
        return True, "El encargo afecta a código, configuración o instrucciones; requiere una decisión de integración."
    approval = task.get("approval") or {}
    reviewer = work.get("bindings", {}).get((task.get("plan") or {}).get("verify"))
    if (not reviewer or approval.get("sha") != task["head"] or approval.get("decision") != "approve"
            or approval.get("actor") != "member-" + reviewer):
        return True, "Falta la revisión independiente de esta versión del documento."
    if any(re.search(r"```|~~~|javascript:|data:|<\s*/?\s*(?:script|iframe|object|embed|form|input|button|link|meta|svg|math)\b"
                     r"|\bon\w+\s*=|^.[ \t]*\.\.\s+\w+::", line, re.I)
           for line in changed):
        return True, "El documento cambia marcado activo o instrucciones de ejemplo; revisa esas líneas."
    return False, "El encargo solo modifica texto documental de alcance reducido y tiene revisión independiente."


def _readonly_git_call(process, call):
    """Recognise literal queries to a Git wrapper, never arbitrary subprocess arguments."""
    if (not process.args or not isinstance(process.args[0], (ast.List, ast.Tuple))
            or len(process.args[0].elts) != 2 or not isinstance(process.args[0].elts[0], ast.Constant)
            or process.args[0].elts[0].value != "git" or not isinstance(process.args[0].elts[1], ast.Starred)
            or any(k.arg in {"shell", "executable"} for k in process.keywords) or call.keywords
            or any(not isinstance(a, ast.Constant) or not isinstance(a.value, str) for a in call.args)):
        return False
    args = [a.value for a in call.args]
    return (args in (["status"], ["status", "--short"], ["rev-parse", "HEAD"])
            or args[:-1] in (["config", "--get"], ["config", "--local", "--get"])
            and re.fullmatch(r"[\w.-]+", args[-1]) and not _SENSITIVE.search(args[-1]))


def _regression_test(fn, helper, process, existing):
    """Only accept simple, additive assertions about the inspected test helper."""
    if fn.decorator_list or fn.returns or getattr(fn, "type_params", None) or ast.dump(fn.args) != _TEST_ARGS:
        return False
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    if names & {"self", "patch", "subprocess"}:
        return False
    names.update({"self", "patch", "subprocess"})
    mocks = set()
    exercised = asserted = False
    for stmt in fn.body:
        for node in ast.walk(stmt):
            if not isinstance(node, (ast.Assign, ast.With, ast.withitem, ast.Expr, ast.Call, ast.keyword,
                                     ast.Attribute, ast.Name, ast.Constant, ast.List, ast.Tuple, ast.Load, ast.Store)):
                return False
            if isinstance(node, ast.Attribute) and (node.attr.startswith("__") or isinstance(node.ctx, ast.Store)):
                return False
            if isinstance(node, ast.Name) and node.id not in names:
                return False
            if isinstance(node, ast.Assign) and (len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name)
                    or not isinstance(node.value, (ast.Constant, ast.List, ast.Tuple, ast.Call))):
                return False
            if isinstance(node, ast.withitem):
                if not isinstance(node.context_expr, ast.Call):
                    return False
                context = ast.unparse(node.context_expr.func)
                if context not in {"patch.object", "self.assertRaises"}:
                    return False
                if context == "patch.object" and isinstance(node.optional_vars, ast.Name):
                    mocks.add(node.optional_vars.id)
            if not isinstance(node, ast.Call):
                continue
            name = ast.unparse(node.func)
            if name == "self." + helper:
                if (node.keywords or not all(isinstance(a, ast.Constant) for a in node.args)
                        or ast.dump(node) not in existing and not _readonly_git_call(process, node)):
                    return False
                exercised = True
            elif name == "patch.object":
                if (len(node.args) != 2 or ast.unparse(node.args[0]) != "subprocess"
                        or not isinstance(node.args[1], ast.Constant) or node.args[1].value != process.func.attr
                        or any(k.arg not in {"side_effect", "return_value"} or isinstance(k.value, ast.Attribute)
                               for k in node.keywords)):
                    return False
            elif name in {"self.assertEqual", "self.assertIs", "self.assertTrue", "self.assertFalse",
                          "self.assertIsNone", "self.assertIsInstance", "self.assertRaises"}:
                if name == "self.assertRaises" and (len(node.args) != 1 or node.keywords):
                    return False
                asserted = True
            elif name not in {"subprocess.TimeoutExpired", "subprocess.CalledProcessError"} and not (
                    isinstance(node.func, ast.Attribute) and node.func.attr == "assert_called_once_with"
                    and isinstance(node.func.value, ast.Name) and node.func.value.id in mocks):
                return False
    return exercised and asserted


def _only_regressions(before, after, report, process):
    # Subtract only new test methods from the same class, then compare the entire
    # module. Existing test bodies, setup, decorators and imports remain frozen.
    if not report.get("is_test") or not evidence.is_test_file(report["path"]) or report["symbol"].count(".") != 1:
        return False
    owner, helper = report["symbol"].split(".")
    (old,), (new,) = ([n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == owner]
                      for tree in (before, after))
    names = {getattr(n, "name", "") for n in old.body} | {n.id for n in ast.walk(old) if isinstance(n, ast.Name)}
    tests = [n for n in new.body if isinstance(n, ast.FunctionDef) and n.name.startswith("test_") and n.name not in names]
    existing = {ast.dump(n) for n in ast.walk(old) if isinstance(n, ast.Call)}
    if (not tests or len({n.name for n in tests}) != len(tests)
            or not all(_regression_test(n, helper, process, existing) for n in tests)):
        return False
    for fn in tests:
        new.body.remove(fn)
    # A mock import must be used by the additions and cannot change the binding
    # of any reference in the original file.
    if (any(isinstance(n, ast.Name) and n.id == "patch" for fn in tests for n in ast.walk(fn))
            and not any(getattr(n, "id", None) == "patch" or getattr(n, "name", None) == "patch"
                        or getattr(n, "asname", None) == "patch" for n in ast.walk(before))):
        for node in after.body:
            if isinstance(node, ast.ImportFrom) and ast.unparse(node) == "from unittest.mock import patch":
                after.body.remove(node)
                break
    return ast.dump(before) == ast.dump(after)


def _timeout_decision(before, after, report):
    index = report.get("occurrence", 0)
    old = evidence._target_calls(before, report)[index]
    new = evidence._target_calls(after, report)[index]
    # The probe exercises controlled processes. It cannot prove an extreme deadline
    # is appropriate for this project, even when the number is technically valid.
    seconds = evidence._timeout(new).value
    if not 1 <= seconds <= 600:
        return True, f"Revisa si el límite de {seconds} s es adecuado. La integración automática admite de 1 a 600 s."
    new.keywords = old.keywords
    if ast.dump(before) == ast.dump(after):
        return False, "Solo se ha acotado la espera de la llamada comprobada en el ensayo aislado."
    if _only_regressions(before, after, report, old):
        return False, "Se ha acotado la espera. Las pruebas de regresión añadidas se han revisado de forma estática."
    return True, f"Además del límite de espera, hay cambios en {report['path']} que el ensayo no cubre. Revisa esas líneas."


def _private_default(before, after, report):
    symbol, param = report["symbol"], report["anchor"]
    if not any(p.startswith("_") and not p.startswith("__") for p in symbol.split(".")):
        return False
    old = evidence._function(before, symbol)
    if old.decorator_list:
        return False  # A decorated helper can be registered as a public endpoint.
    default = dict(evidence._defaults(old))[param]
    if not (isinstance(default, ast.List) and not default.elts
            or isinstance(default, ast.Dict) and not default.keys):
        return False
    # Construct the expected guard locally. The parameter name comes from the
    # original AST. No text from a project is evaluated or imported.
    guard = ast.If(test=ast.Compare(left=ast.Name(id=param, ctx=ast.Load()), ops=[ast.Is()],
                                   comparators=[ast.Constant(None)]),
                   body=[ast.Assign(targets=[ast.Name(id=param, ctx=ast.Store())], value=default)],
                   orelse=[])
    old.body.insert(int(ast.get_docstring(old) is not None), guard)
    for defaults in (old.args.defaults, old.args.kw_defaults):
        for i, value in enumerate(defaults):
            if value is default:
                defaults[i] = ast.Constant(None)
    return ast.dump(before) == ast.dump(after)


def assess(room, task, work) -> tuple[bool, str]:
    """Return whether the reviewed change needs a human decision, and why."""
    try:
        base, head, path = task["base"], task["head"], work["path"]
        report, proof = work.get("report") or {}, work.get("proof") or {}
        if (not all(re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", rev) for rev in (base, head))
                or not proof.get("ok") or proof.get("sha") != head
                or report.get("sha") != base or report.get("path") != path):
            return True, "Falta vincular la inspección y las comprobaciones a esta versión."
        scope = re.sub(r"([a-z])([A-Z])", r"\1 \2", path + " " + report["symbol"]).replace("_", " ")
        if _SENSITIVE.search(scope):
            return True, "El cambio afecta a un componente sensible de seguridad, datos o despliegue."
        diff = git(room.root, "diff", "--raw", "--patch", "--no-color", "--no-renames",
                   "--no-ext-diff", "--no-textconv", "-U0", base, head)
        entries, _, patch = diff.partition("\n\n")
        if not re.fullmatch(r":(100644|100755) \1 [0-9a-f]+ [0-9a-f]+ M\t" + re.escape(path), entries):
            return True, "La entrega cambia archivos o permisos fuera del alcance previsto."
        # Exclude the two file headers. A binary or suppressed patch has no hunks.
        _, hunk, body = patch.partition("\n@@ ")
        changed = [line for line in body.splitlines() if line.startswith(("+", "-"))]
        if not hunk or not changed:
            return True, "Git no ha proporcionado un cambio de texto verificable."
        if len(changed) > 80 or sum(map(len, changed)) > 6400:
            return True, "El volumen del cambio requiere una revisión de conjunto."
        if _DIRECTIVE.search(patch):
            return True, "El cambio afecta a directivas de ejecución o comprobación."
        rule = report["rule"]
        if rule == "requested-change":
            if not entries.startswith(":100644 100644 "):
                return True, "El documento tiene permisos de ejecución; revisa el efecto del cambio."
            return _requested_document(task, work, changed)
        if rule not in {"timeout", "docstring", "mutable-default"} or not path.endswith((".py", ".pyw")):
            return True, "El efecto del cambio no se puede aislar con las comprobaciones disponibles."
        original, candidate = (source(room.root, sha, path) for sha in (base, head))
        try:
            evidence.validate_change(path, original, candidate, report)
        except ValueError as exc:
            return True, str(exc)
        before, after = ast.parse(original), ast.parse(candidate)
        if rule == "timeout":
            if not proof.get("tested"):
                return True, "Falta comprobar el límite de espera con un proceso de ensayo para esta versión."
            return _timeout_decision(before, after, report)
        if rule == "docstring":
            doc = ast.get_docstring(evidence._function(after, report["symbol"]))
            if doc and ">>>" not in doc and ".. doctest::" not in doc:
                return False, "Solo cambia la documentación de la función. Se conserva el código ejecutable."
            return True, "Revisa los ejemplos de la documentación. Pueden ejecutarse como pruebas."
        if _private_default(before, after, report):
            return False, "Solo se inicializa un valor mutable dentro de una función interna."
        return True, f"Revisa cómo cambia el valor predeterminado de {report['symbol']} para quienes llaman a la función."
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, SyntaxError, OSError,
            RecursionError, subprocess.SubprocessError):
        return True, "No se ha podido aislar el cambio en la versión revisada."
