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
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time

from .config import check
from .canvas_game import check_game, is_driving_game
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


def _ast_symbol_span(code, symbol):
    """Locate a unique function or class line span (0-based start, end) in Python source."""
    if not symbol or not isinstance(symbol, str):
        return None
    target = symbol.strip().split(".")[-1]
    if not target:
        return None
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return None
    matches = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == target:
            start = int(getattr(node, "lineno", 0) or 0)
            end = int(getattr(node, "end_lineno", 0) or 0)
            if start and node.decorator_list:
                dec_lines = [int(getattr(d, "lineno", start) or start) for d in node.decorator_list]
                if dec_lines:
                    start = min([start, *dec_lines])
            if start and end and end >= start:
                matches.append((start - 1, end))
    return matches[0] if len(matches) == 1 else None


def _reindent_block(repl_text, target_indent, newline):
    dedented = textwrap.dedent(repl_text.replace("\r\n", "\n").replace("\r", "\n"))
    out = []
    for ln in dedented.split("\n"):
        out.append((target_indent + ln) if ln.strip() else "")
    return newline.join(out)


def _fuzzy_replace_once(updated, needle, repl, *, symbol="", is_python=False):
    """Deterministic 4-stage patch matcher: exact -> line/CRLF-normalized -> re-indented unique block -> AST symbol."""
    if needle and needle in updated:
        check(updated.count(needle) == 1, "El bloque search aparece más de una vez; indica contexto único")
        return updated.replace(needle, repl, 1)

    nl = "\r\n" if "\r\n" in updated else "\n"
    has_trailing_nl = updated.endswith(("\n", "\r\n"))
    src_lines = updated.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if has_trailing_nl and src_lines and src_lines[-1] == "":
        src_lines = src_lines[:-1]

    if needle:
        needle_norm = needle.replace("\r\n", "\n").replace("\r", "\n")
        if needle_norm.endswith("\n"):
            needle_norm = needle_norm[:-1]
        n_lines = needle_norm.split("\n")
        k = len(n_lines)

        # Stage 2: CRLF + trailing horizontal whitespace tolerant unique match
        if k > 0 and k <= len(src_lines):
            n_rstripped = [ln.rstrip(" \t") for ln in n_lines]
            if any(n_rstripped):
                hits = [
                    i for i in range(len(src_lines) - k + 1)
                    if [src_lines[i + j].rstrip(" \t") for j in range(k)] == n_rstripped
                ]
                check(len(hits) <= 1, "El bloque search aparece más de una vez; indica contexto único")
                if len(hits) == 1:
                    idx = hits[0]
                    rep_norm = repl.replace("\r\n", "\n").replace("\r", "\n")
                    if rep_norm.endswith("\n") and not needle.endswith(("\n", "\r\n")):
                        rep_norm = rep_norm[:-1]
                    rep_lines = rep_norm.split("\n")
                    merged = src_lines[:idx] + rep_lines + src_lines[idx + k:]
                    return nl.join(merged) + (nl if has_trailing_nl else "")

        # Stage 3: Indentation-tolerant unique block match with automatic re-indentation
        non_empty = [ln for ln in n_lines if ln.strip()]
        if k > 0 and k <= len(src_lines) and (len(non_empty) >= 2 or (len(non_empty) == 1 and len(non_empty[0].strip()) >= 12)):
            n_dedent = [ln.rstrip(" \t") for ln in textwrap.dedent("\n".join(n_lines)).split("\n")]
            ind_hits = []
            for i in range(len(src_lines) - k + 1):
                window = src_lines[i:i + k]
                w_dedent = [ln.rstrip(" \t") for ln in textwrap.dedent("\n".join(window)).split("\n")]
                if w_dedent == n_dedent:
                    ind_hits.append(i)
            check(len(ind_hits) <= 1, "El bloque search aparece más de una vez; indica contexto único")
            if len(ind_hits) == 1:
                idx = ind_hits[0]
                window = src_lines[idx:idx + k]
                first_real = next((ln for ln in window if ln.strip()), "")
                base_indent = first_real[:len(first_real) - len(first_real.lstrip(" \t"))]
                rep_clean = repl.replace("\r\n", "\n").replace("\r", "\n")
                if rep_clean.endswith("\n"):
                    rep_clean = rep_clean[:-1]
                reindented = _reindent_block(rep_clean, base_indent, "\n").split("\n")
                merged = src_lines[:idx] + reindented + src_lines[idx + k:]
                return nl.join(merged) + (nl if has_trailing_nl else "")

    # Stage 4: Explicit Python AST symbol anchor when symbol is explicitly provided and unique
    if is_python and symbol:
        span = _ast_symbol_span(updated, symbol)
        if span is not None:
            s_idx, e_idx = span
            window = src_lines[s_idx:e_idx]
            first_real = next((ln for ln in window if ln.strip()), "")
            base_indent = first_real[:len(first_real) - len(first_real.lstrip(" \t"))]
            rep_clean = repl.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
            reindented = _reindent_block(rep_clean, base_indent, "\n").split("\n")
            merged = src_lines[:s_idx] + reindented + src_lines[e_idx:]
            return nl.join(merged) + (nl if has_trailing_nl else "")

    raise ValueError("Un bloque search no coincide exactamente con la versión base del archivo")


def apply_structured_edits(base_code, edits, *, is_python=False):
    check(isinstance(edits, list) and bool(edits), "Lista de bloques de edición vacía")
    updated = base_code
    for item in edits:
        check(isinstance(item, dict) and ("replace" in item) and ("search" in item or (is_python and item.get("symbol"))),
              "Cada edición requiere campos search y replace")
        needle = str(item.get("search") or "")
        repl = str(item["replace"])
        sym = str(item.get("symbol") or "").strip()
        check(bool(needle) or bool(sym),
              "Un bloque search no coincide exactamente con la versión base del archivo")
        updated = _fuzzy_replace_once(updated, needle, repl, symbol=sym, is_python=is_python)
    return updated


def static_check(path, code):
    check(isinstance(code, str) and 0 < len(code.encode("utf-8")) <= MAX_SOURCE_BYTES and "\0" not in code,
          "Contenido vacío, binario o demasiado largo")
    if path.endswith((".py", ".pyw")):
        try:
            tree = ast.parse(code, filename=path)
            compile(tree, path, "exec")
        except SyntaxError as exc:
            raise ValueError(f"Sintaxis inválida en {path}:{exc.lineno}: {exc.msg}") from None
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


def _normalize_change(repo, parent_sha, base_sha, item, scope, *, default_path=None):
    check(isinstance(item, dict), "Cada cambio debe ser un objeto JSON.")
    path = str(item.get("path") or default_path or "").strip().replace("\\", "/")
    check(path in scope, "El parche apunta a un archivo fuera del alcance autorizado: " + str(path))
    edits = item.get("edits")
    content = item.get("content")
    exists = bool(run_git(repo, "ls-tree", parent_sha, "--", path))
    create = bool(item.get("create")) or (not exists and content is not None and edits is None)
    if create:
        check(parent_sha == base_sha, "La creación solo se permite sobre la base inicial del encargo.")
        check(not exists, "El archivo autorizado para crear ya existe: " + path)
        check(isinstance(content, str) and edits is None, "Para crear un archivo se necesita content completo, sin edits.")
        base_code = ""
    else:
        base_code = read_blob(repo, parent_sha, path)
    if edits is not None and content is None:
        new_code = apply_structured_edits(base_code, edits, is_python=path.endswith((".py", ".pyw")))
    elif isinstance(content, str):
        new_code = content
    else:
        raise ValueError("Cada cambio debe incluir content o edits válidos: " + path)
    check(new_code != base_code, "El parche no introduce cambios respecto a la versión actual: " + path)
    summary = static_check(path, new_code)
    return {"path": path, "new_code": new_code, "create": create, "summary": summary}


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
    changes=None,
    before_publish=None,
):
    """Apply one or more structured file changes in an isolated Git index without modifying the user's checkout."""
    scope = list(allowed_paths) if allowed_paths is not None else [path]
    check(scope and all(valid_scope_path(p) for p in scope), "Alcance de archivos inválido")
    check(len(scope) <= 5, "La entrega incluye demasiados archivos; máximo 5 por turno.")
    parent_sha = expected_head or base_sha
    items = changes if isinstance(changes, list) and changes else [{"path": path, "content": content, "edits": edits, "create": create}]
    normalized = []
    seen = set()
    for item in items:
        change = _normalize_change(repo, parent_sha, base_sha, item, scope, default_path=path)
        check(change["path"] not in seen, "El parche repite el mismo archivo: " + change["path"])
        seen.add(change["path"])
        normalized.append(change)
    check(normalized, "El parche no incluye cambios válidos.")

    with tempfile.TemporaryDirectory(prefix="dotkit-idx-") as tmp:
        index = Path(tmp) / "index"
        run_git(repo, "read-tree", parent_sha, index=index)
        summaries = []
        for change in normalized:
            oid = run_git(repo, "hash-object", "-w", "--stdin", data=change["new_code"].encode("utf-8"))
            run_git(repo, "update-index", *(["--add"] if change["create"] else []), "--cacheinfo", "100644", oid, change["path"], index=index)
            summaries.append(f"{change['path']}: {change['summary']}")
        tree = run_git(repo, "write-tree", index=index)
        check(tree not in set(rejected_trees), "El contenido coincide con una entrega ya rechazada")
        sha = run_git(repo, "commit-tree", tree, "-p", parent_sha, "-m", commit_message)
        changed = validate_scope(repo, base_sha, sha, scope)
        diff = run_git(repo, "diff", "--no-ext-diff", "--no-textconv", base_sha, sha, "--", *changed)
        result = dict(sha=sha, tree=tree, path=normalized[0]["path"], paths=changed, diff=diff, summary=" | ".join(summaries))
        if before_publish:
            before_publish(result)
        if branch_ref:
            current_ref = run_git(repo, "for-each-ref", "--format=%(objectname)", branch_ref)
            if current_ref != sha:
                check(not current_ref or current_ref == parent_sha, "La rama de trabajo cambió durante la entrega.")
                expected = "0" * len(parent_sha) if not current_ref else current_ref
                run_git(repo, "update-ref", branch_ref, sha, expected)
    return result


def run_smoke_checks(repo, sha, paths, *, timeout=20, focal_tests=None, goal="", intermediate=False):
    check(isinstance(sha, str) and bool(SHA.fullmatch(sha)), "SHA invalido para smoke checks")
    paths = [str(p).strip().replace("\\", "/") for p in (paths or []) if str(p).strip()]
    if not paths:
        return dict(ok=True, tested=False, summary="Sin archivos para smoke check.")
    results = []
    behavior = {}
    node = shutil.which("node")
    with tempfile.TemporaryDirectory(prefix="dotkit-smoke-") as tmp:
        wt = Path(tmp) / "worktree"
        try:
            run_git(repo, "worktree", "add", "--detach", str(wt), sha)
            for path in paths[:5]:
                full = wt / path
                if not full.exists() or not full.is_file():
                    return dict(ok=False, tested=True, summary=f"Smoke check fallo: falta {path} en el worktree.")
                suffix = Path(path).suffix.lower()
                if suffix in (".py", ".pyw"):
                    proc = subprocess.run([sys.executable, "-m", "py_compile", path], cwd=str(wt), capture_output=True, timeout=timeout,
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if proc.returncode != 0:
                        err = ((proc.stdout or b"") + b"\n" + (proc.stderr or b"")).decode("utf-8", "replace").strip()[-800:]
                        return dict(ok=False, tested=True, summary=f"Smoke check Python fallo en {path}.", stdout=err)
                    results.append(f"py_compile:{path}")
                elif suffix == ".json":
                    try:
                        json.loads(full.read_text(encoding="utf-8"))
                    except Exception as exc:
                        return dict(ok=False, tested=True, summary=f"Smoke check JSON fallo en {path}: {exc}")
                    results.append(f"json:{path}")
                elif suffix in (".js", ".mjs", ".cjs"):
                    if not node:
                        results.append(f"node-skip:{path}")
                        continue
                    proc = subprocess.run([node, "--check", path], cwd=str(wt), capture_output=True, timeout=timeout,
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if proc.returncode != 0:
                        out = ((proc.stdout or b"") + b"\n" + (proc.stderr or b"")).decode("utf-8", "replace").strip()[-800:]
                        return dict(ok=False, tested=True, summary=f"Smoke check JS falló en {path}.", stdout=out)
                    else:
                        results.append(f"node-check:{path}")
                elif suffix in (".html", ".htm"):
                    text = full.read_text(encoding="utf-8")
                    if not re.search(r"<[a-z][\w:-]*(?:\s[^<>]*|/?)>", text, re.IGNORECASE):
                        return dict(ok=False, tested=True, summary=f"Smoke check HTML falló en {path}: falta marcado HTML.")
                    results.append(f"html:{path}")
                    if is_driving_game(path, goal):
                        report = check_game(text, timeout=timeout, goal=goal, intermediate=intermediate)
                        behavior[path] = report
                        if not report["ok"]:
                            return dict(ok=False, tested=report["tested"], sha=sha,
                                        summary=f"{path}: {report['summary']}", checks=results, behavior=behavior)
                        results.append(report["summary"])
                else:
                    full.read_text(encoding="utf-8")
                    results.append(f"utf8:{path}")
            for tpath in [str(tp).strip().replace("\\", "/") for tp in (focal_tests or []) if str(tp).strip()][:2]:
                if valid_scope_path(tpath) and (wt / tpath).is_file():
                    env = {
                        k: v for k, v in os.environ.items()
                        if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "LANG", "TEMP", "TMP", "HOME", "USERPROFILE", "PATHEXT"}
                    }
                    env["PYTHONDONTWRITEBYTECODE"] = "1"
                    proc = subprocess.run([sys.executable, "-m", "unittest", tpath], cwd=str(wt), env=env,
                                          stdin=subprocess.DEVNULL, capture_output=True, timeout=min(timeout, 12),
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if proc.returncode != 0:
                        out = ((proc.stdout or b"") + b"\n" + (proc.stderr or b"")).decode("utf-8", "replace").strip()[-1200:]
                        return dict(ok=False, tested=True, summary=f"Test unitario focal falló ({tpath}): corrígelo antes de revisión.", stdout=out)
                    results.append(f"unittest:{tpath}")
        except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
            return dict(ok=False, tested=True, summary=f"No se pudo completar el smoke check: {str(exc)[:240]}")
        finally:
            try:
                run_git(repo, "worktree", "remove", "--force", str(wt))
            except ValueError:
                pass
    return dict(ok=True, tested=True, sha=sha, summary="Smoke checks OK" + (": " + ", ".join(results) if results else "."),
                checks=results, behavior=behavior)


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
