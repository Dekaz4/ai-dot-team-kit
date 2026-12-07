"""Use only existing blobs chosen by the operator. Never run repository code or hooks."""
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def git(repo, *args, data=None, index=None, raw=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and not k.endswith("_API_KEY")}
    env.update(GIT_AUTHOR_NAME="Dot Chat", GIT_AUTHOR_EMAIL="dotchat@localhost",
               GIT_COMMITTER_NAME="Dot Chat", GIT_COMMITTER_EMAIL="dotchat@localhost",
               GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_NO_REPLACE_OBJECTS="1", GIT_LITERAL_PATHSPECS="1")
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    p = subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=" + os.devnull,
                        "-c", "core.fsmonitor=false", "-c", "commit.gpgSign=false", *args],
                       env=env, input=data, capture_output=True, timeout=20)
    if p.returncode:
        raise ValueError("Git rechazó " + args[0] + ". Comprueba referencias y permisos.")
    return p.stdout if raw else p.stdout.decode("utf8").strip()


def canonical(repo):
    root = Path(repo).resolve(strict=True)
    if Path(git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("Elige la raíz del repositorio")
    common = Path(git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    return str(root), os.path.normcase(str(common))


def source(repo, head, path):
    if (not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,160}\.(py|json|txt|md)", path)
            or any(x.startswith(".") or not x for x in path.split("/"))
            or any(word in path.lower() for word in ("secret", "credential", "password", "token", "private_key"))):
        raise ValueError("Elige un archivo de texto permitido, sin secretos, relativo a la raíz")
    entry = git(repo, "ls-tree", head, "--", path)
    if not entry.startswith("100644 blob ") or entry.split("\t")[-1] != path:
        raise ValueError("Se requiere un archivo regular ya versionado")
    obj = head + ":" + path
    if int(git(repo, "cat-file", "-s", obj)) > 12000:
        raise ValueError("El piloto admite archivos de hasta 12 000 bytes")
    return git(repo, "cat-file", "blob", obj, raw=True).decode("utf8")


def check_code(path, code):
    if not isinstance(code, str) or not 0 < len(code.encode()) <= 12000 or "\0" in code:
        raise ValueError("Contenido vacío, binario o demasiado largo")
    if path.endswith(".py"):
        tree = ast.parse(code, filename=path)
        compile(tree, path, "exec")
        return "Compilación Python sin ejecución · salida 0"
    if path.endswith(".json"):
        json.loads(code)
        return "Lectura JSON · salida 0"
    return "Texto UTF-8 · salida 0"


def candidate(repo, task, path, code, ref, guard, save):
    head = task["head"]
    base = source(repo, head, path)
    if base == code:
        raise ValueError("La propuesta no modifica el archivo")
    result = check_code(path, code)
    with tempfile.TemporaryDirectory() as d:
        index = Path(d) / "index"
        guard()
        git(repo, "read-tree", head, index=index)
        oid = git(repo, "hash-object", "-w", "--stdin", data=code.encode())
        git(repo, "update-index", "--cacheinfo", "100644", oid, path, index=index)
        tree = git(repo, "write-tree", index=index)
        sha = git(repo, "commit-tree", tree, "-p", head, "-m", task["id"] + " · " + path)
        diff = git(repo, "diff", "--no-ext-diff", "--no-textconv", head, sha, "--", path)
        save(sha, result, diff)
        guard()
        publish(repo, ref, head, sha, task["base"])
        return sha, result, diff


def publish(repo, ref, head, sha, base):
    if git(repo, "for-each-ref", "--format=%(objectname)", ref) == sha:
        return
    expected = "0" * len(head) if head == base else head
    git(repo, "update-ref", ref, sha, expected)
