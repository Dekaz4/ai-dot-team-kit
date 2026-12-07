"""Use only existing blobs chosen by the operator. Never run repository code or hooks."""
import ast
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile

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


def git(repo, *args, data=None, index=None, raw=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and not k.endswith("_API_KEY")}
    env.update(
        GIT_AUTHOR_NAME="Dot Chat",
        GIT_AUTHOR_EMAIL="dotchat@localhost",
        GIT_COMMITTER_NAME="Dot Chat",
        GIT_COMMITTER_EMAIL="dotchat@localhost",
        GIT_TERMINAL_PROMPT="0",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_LITERAL_PATHSPECS="1",
    )
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    p = subprocess.run(
        [
            "git", "-C", str(repo),
            "-c", "core.hooksPath=" + os.devnull,
            "-c", "core.fsmonitor=false",
            "-c", "commit.gpgSign=false",
            *args,
        ],
        env=env,
        input=data,
        capture_output=True,
        timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if p.returncode:
        raise ValueError("Git rechazó " + args[0] + ". Comprueba referencias y permisos.")
    return p.stdout if raw else p.stdout.decode("utf8").strip()


def canonical(repo):
    root = Path(repo).resolve(strict=True)
    if Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("Elige la raíz del repositorio")
    common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    return str(root), os.path.normcase(str(common))


def valid_relpath(path):
    return (
        isinstance(path, str)
        and bool(re.fullmatch(_EXT_PATTERN, path))
        and not any(x.startswith(".") or x in ("", "..") or x in _SKIP_DIRS for x in path.split("/"))
        and not any(word in path.lower() for word in _SECRET_WORDS)
    )


def source(repo, head, path):
    if not valid_relpath(path):
        raise ValueError("Elige un archivo de texto permitido, sin secretos, relativo a la raíz")
    entry = git(repo, "ls-tree", head, "--", path)
    if not entry.startswith(("100644 blob ", "100755 blob ")) or entry.split("\t")[-1] != path:
        raise ValueError("Se requiere un archivo regular ya versionado")
    obj = head + ":" + path
    if int(git(repo, "cat-file", "-s", obj)) > MAX_SOURCE_BYTES:
        raise ValueError(f"El archivo supera el límite permitido de {MAX_SOURCE_BYTES // 1000} KB")
    return git(repo, "cat-file", "blob", obj, raw=True).decode("utf8")


def list_tracked_files(repo, head="HEAD", limit=250):
    try:
        raw = git(repo, "ls-tree", "-rlz", head, raw=True)
    except ValueError:
        return []
    files = []
    for row in raw.split(b"\0"):
        if not row or not row.startswith((b"100644 blob ", b"100755 blob ")):
            continue
        header, path_bytes = row.split(b"\t", 1)
        size = int(header.split()[-1])
        path = path_bytes.decode("utf-8", "replace")
        if 0 < size <= MAX_SOURCE_BYTES and valid_relpath(path):
            p = PurePosixPath(path)
            if not any(part in _SKIP_DIRS for part in p.parts):
                files.append({"path": path, "size": size})
                if len(files) >= limit:
                    break
    return files


def apply_edits(base_code, edits):
    if not isinstance(edits, list) or not edits:
        raise ValueError("Lista de bloques de edición vacía")
    updated = base_code
    for item in edits:
        if not isinstance(item, dict) or "search" not in item or "replace" not in item:
            raise ValueError("Cada edición requiere campos search y replace")
        needle, repl = item["search"], item["replace"]
        if not isinstance(needle, str) or not isinstance(repl, str):
            raise ValueError("Los bloques search y replace deben ser texto")
        if not needle or needle not in updated:
            raise ValueError("Un bloque search no coincide exactamente con el archivo actual")
        if updated.find(needle) != updated.rfind(needle):
            raise ValueError("El bloque search es ambiguo. Incluye contexto que identifique una sola ubicación.")
        updated = updated.replace(needle, repl, 1)
    return updated


def check_code(path, code):
    if not isinstance(code, str) or not 0 < len(code.encode("utf-8")) <= MAX_SOURCE_BYTES or "\0" in code:
        raise ValueError("Contenido vacío, binario o demasiado largo")
    if path.endswith((".py", ".pyw")):
        tree = ast.parse(code, filename=path)
        compile(tree, path, "exec")
        return "Compilación Python sin ejecución · salida 0"
    if path.endswith(".json"):
        json.loads(code)
        return "Lectura JSON · salida 0"
    return "Texto UTF-8 validado · salida 0"


def candidate(repo, task, path, code, ref, guard, save, extra_files=None):
    head = task["head"]
    updates = {}
    if extra_files and isinstance(extra_files, dict):
        for fpath, fcode in extra_files.items():
            base = source(repo, head, fpath)
            if base != fcode:
                updates[fpath] = fcode
    else:
        base = source(repo, head, path)
        if base == code:
            raise ValueError("La propuesta no modifica el archivo")
        updates[path] = code

    if not updates:
        raise ValueError("La propuesta no introduce cambios respecto a la versión base")

    checks = [f"{fpath}: {check_code(fpath, fcode)}" for fpath, fcode in updates.items()]
    result = "\n".join(checks) if len(checks) > 1 else checks[0].split(": ", 1)[-1]

    with tempfile.TemporaryDirectory() as d:
        index = Path(d) / "index"
        guard()
        git(repo, "read-tree", head, index=index)
        for fpath, fcode in updates.items():
            oid = git(repo, "hash-object", "-w", "--stdin", data=fcode.encode("utf-8"))
            git(repo, "update-index", "--cacheinfo", "100644", oid, fpath, index=index)
        tree = git(repo, "write-tree", index=index)
        label_paths = ", ".join(list(updates)[:3])
        sha = git(repo, "commit-tree", tree, "-p", head, "-m", task["id"] + " · " + label_paths)
        diff = git(repo, "diff", "--no-ext-diff", "--no-textconv", head, sha, "--", *updates.keys())
        save(sha, result, diff)
        guard()
        publish(repo, ref, head, sha, task["base"])
        return sha, result, diff


def publish(repo, ref, head, sha, base):
    if git(repo, "for-each-ref", "--format=%(objectname)", ref) == sha:
        return
    expected = "0" * len(head) if head == base else head
    git(repo, "update-ref", ref, sha, expected)
