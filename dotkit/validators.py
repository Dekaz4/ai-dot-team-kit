"""Standalone Git, scope, isolated patch, test and integration validators.

Extracted from DotKit's internal turn cycle so an external coordinator (such as Paperclip + Hermes)
can validate scope, apply structured patches in an isolated index, run allowlisted tests in a
temporary worktree, enforce independent reviews and verify post-merge / squash integration.
"""
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .config import check
from .proof import Proof, SHA

ALLOWED_EXTENSIONS = (
    "py", "pyw", "json", "txt", "md", "rst", "html", "htm", "css", "scss",
    "js", "mjs", "cjs", "jsx", "ts", "tsx", "vue", "svelte", "yaml", "yml",
    "toml", "ini", "cfg", "sql", "sh", "ps1", "c", "cpp", "h", "hpp",
    "rs", "go", "java", "kt", "cs", "rb", "php", "lua",
)
MAX_SOURCE_BYTES = 96000
_EXT_PATTERN = r"[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,180}\.(" + "|".join(ALLOWED_EXTENSIONS) + r")"
_SECRET_WORDS = ("secret", "credential", "password", "token", "private_key", ".env", "id_rsa")
_SKIP_DIRS = {".git", ".team", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", "target"}


def _git_env(index=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and not k.endswith("_API_KEY")}
    env.update(
        GIT_AUTHOR_NAME="DotKit Validator",
        GIT_AUTHOR_EMAIL="dotkit@localhost",
        GIT_COMMITTER_NAME="DotKit Validator",
        GIT_COMMITTER_EMAIL="dotkit@localhost",
        GIT_TERMINAL_PROMPT="0",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_LITERAL_PATHSPECS="1",
    )
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    return env


def run_git(repo, *args, data=None, index=None, raw=False, timeout=30):
    proc = subprocess.run(
        [
            "git", "-C", str(repo),
            "-c", "core.hooksPath=" + os.devnull,
            "-c", "core.fsmonitor=false",
            "-c", "commit.gpgSign=false",
            *args,
        ],
        env=_git_env(index=index),
        input=data,
        capture_output=True,
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode:
        raise ValueError("Git rechazó " + args[0] + ". Comprueba referencias, rama y permisos.")
    return proc.stdout if raw else proc.stdout.decode("utf-8", "replace").strip()


def valid_scope_path(path):
    return (
        isinstance(path, str)
        and bool(re.fullmatch(_EXT_PATTERN, path))
        and not any(x.startswith(".") or x in ("", "..") or x in _SKIP_DIRS for x in path.split("/"))
        and not any(word in path.lower() for word in _SECRET_WORDS)
    )


def read_blob(repo, sha, path):
    check(valid_scope_path(path), "Ruta fuera del alcance permitido o sensible: " + str(path))
    check(isinstance(sha, str) and bool(SHA.fullmatch(sha)), "Se requiere el SHA completo de la versión base")
    entry = run_git(repo, "ls-tree", sha, "--", path)
    check(entry.startswith(("100644 blob ", "100755 blob ")) and entry.split("\t")[-1] == path,
          "Se requiere un archivo regular ya versionado en " + sha[:10])
    size = int(run_git(repo, "cat-file", "-s", sha + ":" + path))
    check(size <= MAX_SOURCE_BYTES, f"El archivo supera el límite permitido de {MAX_SOURCE_BYTES // 1000} KB")
    return run_git(repo, "cat-file", "blob", sha + ":" + path, raw=True).decode("utf-8")


def apply_structured_edits(base_code, edits):
    check(isinstance(edits, list) and bool(edits), "Lista de bloques de edición vacía")
    updated = base_code
    for item in edits:
        check(isinstance(item, dict) and "search" in item and "replace" in item,
              "Cada edición requiere campos search y replace")
        needle = str(item["search"])
        repl = str(item["replace"])
        check(bool(needle) and needle in updated,
              "Un bloque search no coincide exactamente con la versión base del archivo")
        check(updated.count(needle) == 1,
              "El bloque search aparece más de una vez; indica contexto único")
        updated = updated.replace(needle, repl, 1)
    return updated


def static_check(path, code):
    check(isinstance(code, str) and 0 < len(code.encode("utf-8")) <= MAX_SOURCE_BYTES and "\0" not in code,
          "Contenido vacío, binario o demasiado largo")
    if path.endswith((".py", ".pyw")):
        tree = ast.parse(code, filename=path)
        compile(tree, path, "exec")
        return "Compilación Python sin ejecución · salida 0"
    if path.endswith(".json"):
        json.loads(code)
        return "Lectura JSON · salida 0"
    return "Texto UTF-8 validado · salida 0"


def validate_scope(repo, base_sha, candidate_sha, allowed_paths):
    """Verify candidate commit descends from base_sha and touches only authorized paths."""
    check(isinstance(base_sha, str) and bool(SHA.fullmatch(base_sha)), "SHA base inválido")
    check(isinstance(candidate_sha, str) and bool(SHA.fullmatch(candidate_sha)), "SHA candidato inválido")
    check(allowed_paths and all(valid_scope_path(p) for p in allowed_paths), "Alcance de archivos inválido")
    run_git(repo, "merge-base", "--is-ancestor", base_sha, candidate_sha)
    changed = [line for line in run_git(repo, "diff", "--name-only", base_sha, candidate_sha).splitlines() if line]
    check(bool(changed), "La entrega no introduce cambios efectivos respecto a la base")
    allowed_set = set(allowed_paths)
    outside = [p for p in changed if p not in allowed_set]
    check(not outside, "La entrega modifica archivos fuera del alcance autorizado: " + ", ".join(outside))
    return changed


def apply_isolated_patch(
    repo,
    base_sha,
    path,
    *,
    allowed_paths=None,
    content=None,
    edits=None,
    branch_ref=None,
    expected_head=None,
    commit_message="dotkit isolated delivery",
    rejected_trees=(),
    create=False,
):
    """Apply a structured patch in an isolated Git index without modifying the user's checkout."""
    scope = list(allowed_paths) if allowed_paths is not None else [path]
    check(path in scope, "El parche apunta a un archivo fuera del alcance autorizado: " + str(path))
    parent_sha = expected_head or base_sha
    if create:
        check(valid_scope_path(path) and scope == [path] and parent_sha == base_sha and SHA.fullmatch(base_sha),
              "La creación solo se permite para el archivo autorizado sobre su base inicial.")
        check(not run_git(repo, "ls-tree", parent_sha, "--", path), "El archivo autorizado para crear ya existe.")
        check(isinstance(content, str) and edits is None, "Para crear el archivo se necesita content completo, sin edits.")
        base_code = ""
    else:
        base_code = read_blob(repo, parent_sha, path)
    if edits is not None and content is None:
        new_code = apply_structured_edits(base_code, edits)
    elif isinstance(content, str):
        new_code = content
    else:
        raise ValueError("El parche debe incluir content o edits válidos")
    check(new_code != base_code, "El parche no introduce cambios respecto a la versión actual")
    summary = static_check(path, new_code)

    with tempfile.TemporaryDirectory(prefix="dotkit-idx-") as tmp:
        index = Path(tmp) / "index"
        run_git(repo, "read-tree", parent_sha, index=index)
        oid = run_git(repo, "hash-object", "-w", "--stdin", data=new_code.encode("utf-8"))
        run_git(repo, "update-index", *(["--add"] if create else []), "--cacheinfo", "100644", oid, path, index=index)
        tree = run_git(repo, "write-tree", index=index)
        check(tree not in set(rejected_trees), "El contenido coincide con una entrega ya rechazada")
        sha = run_git(repo, "commit-tree", tree, "-p", parent_sha, "-m", commit_message)
        validate_scope(repo, base_sha, sha, scope)
        diff = run_git(repo, "diff", "--no-ext-diff", "--no-textconv", base_sha, sha, "--", path)
        if branch_ref:
            current_ref = run_git(repo, "for-each-ref", "--format=%(objectname)", branch_ref)
            if current_ref != sha:
                expected = "0" * len(parent_sha) if not current_ref else current_ref
                run_git(repo, "update-ref", branch_ref, sha, expected)
    return dict(sha=sha, tree=tree, path=path, diff=diff, summary=summary)


def run_isolated_tests(repo, sha, command=None, *, timeout=60):
    """Run an explicit allowlisted test command inside a detached temporary worktree without secrets."""
    check(isinstance(sha, str) and bool(SHA.fullmatch(sha)), "SHA inválido para pruebas aisladas")
    if not command:
        return dict(ok=True, tested=False, exit_code=0, summary="Validación estática completada (sin comando de pruebas).",
                    stdout="", duration_ms=0)
    check(isinstance(command, (list, tuple)) and command and all(isinstance(x, str) and x for x in command),
          "Indica el comando de pruebas como lista de argumentos")
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="dotkit-wt-") as tmp:
        wt = Path(tmp) / "worktree"
        try:
            run_git(repo, "worktree", "add", "--detach", str(wt), sha)
            env = {
                k: v for k, v in os.environ.items()
                if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "LANG", "TEMP", "TMP", "HOME", "USERPROFILE", "PATHEXT"}
            }
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            try:
                proc = subprocess.run(
                    list(command),
                    cwd=str(wt),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=timeout,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                duration_ms = int((time.monotonic() - t0) * 1000)
                combined = ((proc.stdout or b"") + b"\n" + (proc.stderr or b"")).decode("utf-8", "replace").strip()
                excerpt = combined[-2400:] if len(combined) > 2400 else combined
                ok = proc.returncode == 0
                summary = f"Pruebas aisladas ({'OK' if ok else 'FALLO'} · salida {proc.returncode} · {duration_ms} ms)"
                return dict(ok=ok, tested=True, exit_code=proc.returncode, summary=summary,
                            stdout=excerpt, duration_ms=duration_ms)
            except subprocess.TimeoutExpired:
                duration_ms = int((time.monotonic() - t0) * 1000)
                return dict(ok=False, tested=True, exit_code=124,
                            summary=f"Pruebas aisladas agotaron el tiempo límite ({timeout} s).",
                            stdout="", duration_ms=duration_ms)
        finally:
            try:
                run_git(repo, "worktree", "remove", "--force", str(wt))
            except ValueError:
                pass


def validate_review(repo, base_sha, head_sha, reviewer_actor, implementer_actors, decision, allowed_paths):
    """Validate an independent review verdict against the exact candidate SHA and scope."""
    check(decision in ("approve", "reject"), "El dictamen debe ser approve o reject")
    check(bool(reviewer_actor) and reviewer_actor not in set(implementer_actors),
          "La revisión debe realizarla una identidad independiente que no haya implementado")
    changed = validate_scope(repo, base_sha, head_sha, allowed_paths)
    tree = run_git(repo, "rev-parse", head_sha + "^{tree}")
    return dict(valid=True, decision=decision, sha=head_sha, tree=tree, changed=changed, reviewer=reviewer_actor)


def verify_integration(repo, target_branch, approved_sha, *, base_sha=None, allow_squash_recheck=True, test_command=None):
    """Re-read target branch after merge; detect ancestry, squash equivalence or drift requiring re-review."""
    proof = Proof(repo, None, target_branch)
    target_sha = proof.target()
    approved_tree = proof.tree(approved_sha)
    target_tree = proof.tree(target_sha)
    if base_sha and target_tree == proof.tree(base_sha):
        return dict(ok=False, integrated=False, needs_rereview=False, mode="reverted",
                    target_sha=target_sha, reason="La rama de destino conserva el árbol base; no integra el cambio.")

    # Direct fast-forward or merge commit preserving ancestry
    is_ancestor = False
    try:
        proof.git("merge-base", "--is-ancestor", approved_sha, target_sha)
        is_ancestor = True
    except ValueError:
        is_ancestor = False

    if is_ancestor and target_tree == approved_tree:
        return dict(ok=True, integrated=True, needs_rereview=False, mode="ancestry",
                    approved_sha=approved_sha, target_sha=target_sha, tree=target_tree,
                    reason="Ascendencia e igualdad de árbol verificadas en " + target_branch)

    # Squash merge or rewritten history: compare resulting tree & re-run tests
    if allow_squash_recheck:
        if target_tree == approved_tree:
            tests = run_isolated_tests(repo, target_sha, test_command) if test_command else dict(ok=True, tested=False, summary="Árbol equivalente verificado.")
            if tests["ok"]:
                return dict(ok=True, integrated=True, needs_rereview=False, mode="squash-verified",
                            approved_sha=approved_sha, target_sha=target_sha, tree=target_tree,
                            tests=tests, reason="Integración squash verificada: contenido idéntico al aprobado.")
            return dict(ok=False, integrated=False, needs_rereview=True, mode="squash-test-failed",
                        approved_sha=approved_sha, target_sha=target_sha, tests=tests,
                        reason="Las pruebas fallaron tras el squash; se requiere nueva revisión.")
        return dict(ok=False, integrated=False, needs_rereview=True, mode="content-diverged",
                    approved_sha=approved_sha, target_sha=target_sha, approved_tree=approved_tree, target_tree=target_tree,
                    reason="El contenido integrado difiere de la versión aprobada; debe reabrirse la revisión.")

    return dict(ok=False, integrated=False, needs_rereview=True, mode="no-ancestry",
                approved_sha=approved_sha, target_sha=target_sha,
                reason="La rama de destino no desciende del SHA aprobado.")
