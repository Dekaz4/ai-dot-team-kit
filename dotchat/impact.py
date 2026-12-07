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


def _isolated_timeout(before, after, report):
    # Only the identified keyword may change. Compare the entire module, including
    # imports, test setup, decorators, assertions and code outside the function.
    index = report.get("occurrence", 0)
    old = evidence._target_calls(before, report)[index]
    new = evidence._target_calls(after, report)[index]
    # The probe exercises controlled processes. It cannot prove an extreme deadline
    # is appropriate for this project, even when the number is technically valid.
    if not 1 <= evidence._timeout(new).value <= 600:
        return False
    new.keywords = old.keywords
    return ast.dump(before) == ast.dump(after)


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
        if rule not in {"timeout", "docstring", "mutable-default"} or not path.endswith((".py", ".pyw")):
            return True, "El efecto del cambio no se puede aislar con las comprobaciones disponibles."
        original, candidate = (source(room.root, sha, path) for sha in (base, head))
        evidence.validate_change(path, original, candidate, report)
        before, after = ast.parse(original), ast.parse(candidate)
        if rule == "timeout" and proof.get("tested") and _isolated_timeout(before, after, report):
            return False, "Solo se ha acotado la espera de la llamada comprobada en el ensayo aislado."
        if rule == "docstring":
            doc = ast.get_docstring(evidence._function(after, report["symbol"]))
            if doc and ">>>" not in doc and ".. doctest::" not in doc:
                return False, "Solo cambia la documentación de la función. Se conserva el código ejecutable."
        if rule == "mutable-default" and _private_default(before, after, report):
            return False, "Solo se inicializa un valor mutable dentro de una función interna."
        return True, "El cambio puede afectar al contrato público o excede la corrección comprobada."
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, SyntaxError, OSError,
            RecursionError, subprocess.SubprocessError):
        return True, "No se ha podido aislar el cambio en la versión revisada."
