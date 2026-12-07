"""Offline, read-only review of a committed tree for the personal Dot."""
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import unicodedata

from dotkit.inspection import _LANG, _SENSITIVE, _SKIP
from .consult import _DOCS, _proposals
from .gitops import MAX_SOURCE_BYTES, valid_relpath
from .store import check, safe


_MAX_FILES = 256
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_PRIVATE = re.compile(r"(?i)(?:github_pat_[a-z0-9_]{12,}|gh[pousr]_[a-z0-9]{12,})")
_IGNORE = set("analiza analizar comprueba revisar revisa revises inspecciona mira codigo este proyecto "
              "local repo repositorio sobre del las los una por para que como con archivo archivos "
              "busca posibles mejoras errores problemas funciona".split())
_RELATED = {"espera": "timeout", "tiempo": "timeout", "bloqueos": "async", "rendimiento": "bucle",
            "red": "requests", "datos": "sql", "consultas": "sql", "pruebas": "test",
            "interfaz": "ui", "agentes": "agent", "modelos": "model", "mensajes": "chat"}


def _read(directory, *args, data=b""):
    # No checkout, lazy fetch, external filters, inherited Git options or account credentials.
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"PATH", "PATHEXT", "WINDIR", "SYSTEMROOT", "TEMP", "TMP", "LANG", "LC_ALL"}}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="",
               GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0",
               GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(
            ["git", "--git-dir=" + str(directory), "-c", "core.hooksPath=" + os.devnull,
             "-c", "core.fsmonitor=false", *args], env=env, input=data, capture_output=True,
            timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("No se pudo leer Git en este PC.") from None
    check(result.returncode == 0, "No se pudo leer la revisión local solicitada.")
    return result.stdout


def _plain(value):
    return "".join(c for c in unicodedata.normalize("NFD", value.casefold()) if not unicodedata.combining(c))


def inspect_local(root, topic="", *, target="HEAD"):
    """Return only fixed descriptions, locations and a revision, never source excerpts."""
    check(isinstance(topic, str) and len(topic) <= 1200, "Acota el tema de la revisión.")
    check(isinstance(target, str) and re.fullmatch(r"[\w][\w./-]{0,239}", target)
          and ".." not in target and target.removeprefix("refs/heads/").casefold() != "team-state",
          "Selecciona una rama de código o una revisión.")
    directory = Path(root).resolve(strict=True) / ".git"
    check(directory.exists() and not directory.is_symlink(), "Falta el repositorio local.")
    if target != "HEAD" and not _SHA.fullmatch(target) and not target.startswith("refs/heads/"):
        target = "refs/heads/" + target
    sha = _read(directory, "rev-parse", "--verify", "--end-of-options", target + "^{commit}").decode().strip()
    check(_SHA.fullmatch(sha), "Git no devolvió una revisión completa.")
    query = _plain(topic.replace("\\", "/"))
    words = set(re.findall(r"[a-z0-9]{3,}", query)) - _IGNORE
    words.update(_RELATED[k] for k in words.intersection(_RELATED))
    named = set(re.findall(r"[\w./-]+\.[a-z0-9]{1,8}\b", query))
    entries = []
    skipped = False
    for row in _read(directory, "ls-tree", "-rlz", sha).split(b"\0"):
        if not row.startswith((b"100644 blob ", b"100755 blob ")):
            continue
        header, raw = row.split(b"\t", 1)
        _, _, oid, size = header.split()
        path = raw.decode("utf8", "replace")
        file = PurePosixPath(path)
        ext = file.suffix.casefold()[1:]
        lang = _LANG.get(ext) or _DOCS.get(ext) or ("Python" if ext == "pyw" else None)
        normalized_path = _plain(path)
        if named and normalized_path not in named and _plain(file.name) not in named:
            continue
        if (not lang or not valid_relpath(path) or _SENSITIVE.search(path) or _PRIVATE.search(path)
                or any(part in _SKIP for part in file.parts) or not 0 < int(size) <= MAX_SOURCE_BYTES):
            skipped = True
            continue
        weight = sum(1 for word in words if word in normalized_path)
        entries.append((-weight, path, lang, oid, int(size)))
    entries.sort()
    related, best, count = [], {}, 0
    for offset in range(0, min(_MAX_FILES, len(entries)), 32):
        batch = entries[offset:offset+32]
        data = _read(directory, "cat-file", "--batch", data=b"".join(item[3] + b"\n" for item in batch))
        cursor = 0
        for weight, path, lang, oid, size in batch:
            end = data.index(b"\n", cursor)
            check(data[cursor:end].split() == [oid, b"blob", str(size).encode()], "Objeto Git no disponible.")
            cursor = end + size + 2
            try:
                body = data[end+1:cursor-1].decode("utf8")
                if "\0" in body or not body.strip() or _PRIVATE.search(body):
                    continue
                safe(body, max_len=MAX_SOURCE_BYTES)
                normalized = _plain(body) if words else ""
                relevance = -4 * weight + sum(1 for word in words if word in normalized)
                most_relevant = 0
                for score, report in _proposals(path, lang, body, sha):
                    rule = report["rule"]
                    if rule in ("sample", "docstring"):
                        continue
                    fact = report["fact"]
                    description = _plain(rule + " " + fact)
                    matched = sum(1 for word in words if word in description)
                    most_relevant = max(most_relevant, matched)
                    if words and not (relevance or matched or named):
                        continue
                    rank = (int(bool(named or weight)), matched, score, relevance)
                    if rule not in best or best[rule][0] < rank:
                        priority = "alta" if score >= 80 else "media" if score >= 45 else "baja"
                        best[rule] = rank, dict(ruta=path, linea=report["line"], motivo=fact, prioridad=priority)
                if relevance or named or not words or most_relevant:
                    related.append((-relevance - most_relevant, path))
                count += 1
            except (ValueError, RecursionError):
                continue
    findings = [v for _, v in sorted(best.values(), key=lambda pair: pair[0], reverse=True)[:4]]
    return dict(revision=sha, archivos=count, parcial=skipped or count < len(entries) or not count,
                hallazgos=findings, relacionados=[path for _, path in sorted(related)[:6]])
