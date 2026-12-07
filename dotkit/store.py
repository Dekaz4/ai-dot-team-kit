"""Publish one immutable snapshot with a Git compare-and-swap, never a checkout."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from uuid import uuid4


REF = "refs/heads/team-state"
STATE = ".team/state.json"
VIEWS = {f".team/{name}" for name in (
    "TEAM.md", "config.json", "BOARD.md", "BACKLOG.md", "DECISIONS.md"
)}
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


class StoreError(RuntimeError):
    """Do not assume a remote write failed when its result is unknown."""


class Conflict(StoreError):
    """A different snapshot has won the turn. Reload before deciding what to do."""


class Store:
    def __init__(self, repo, remote=None):
        self.repo = Path(repo).resolve()
        if remote is not None and (
            not isinstance(remote, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", remote)
        ):
            raise StoreError("Indica el nombre del remoto Git configurado.")
        self.remote = remote
        self._validated = None
        if remote:
            urls = self._git("remote", "get-url", "--all", remote).splitlines()
            push = self._git("remote", "get-url", "--push", "--all", remote).splitlines()
            if len(urls) != 1 or urls != push:
                raise StoreError("El remoto debe tener un único destino para lectura y escritura.")

    def _run(self, *args, data=b""):
        env = os.environ.copy()
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                    "GIT_NAMESPACE", "GIT_PREFIX"):
            env.pop(key, None)
        env.update(GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME="AI Dot Team Kit",
                   GIT_AUTHOR_EMAIL="dotkit@localhost", GIT_COMMITTER_NAME="AI Dot Team Kit",
                   GIT_COMMITTER_EMAIL="dotkit@localhost", GIT_NO_REPLACE_OBJECTS="1")
        try:
            return subprocess.run(
                ["git", "-C", str(self.repo), *args], input=data, capture_output=True,
                env=env, timeout=90, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            raise StoreError("Git no respondió. Comprueba el estado antes de continuar.") from err

    def _git(self, *args, data=b""):
        result = self._run(*args, data=data)
        if result.returncode:
            # A remote's stderr may contain credentials or an authenticated URL.
            raise StoreError(f"No se pudo ejecutar git {args[0]}. Revisa el repositorio y el acceso.")
        return result.stdout

    def _local(self):
        rows = self._git("for-each-ref", "--format=%(refname) %(objectname) %(symref)",
                         REF, "refs/remotes").splitlines()
        found = None
        self._tracked = False
        for row in rows:
            ref, oid, symref = row.split(b" ", 2)
            if ref == REF.encode():
                if self.remote or symref:
                    raise StoreError("Ya existe una rama local team-state. Comprueba el modo del proyecto.")
                found = oid.decode("ascii")
            elif ref.startswith(b"refs/remotes/") and ref.endswith(b"/team-state"):
                if ref != f"refs/remotes/{self.remote}/team-state".encode() or not self.remote:
                    raise StoreError("Hay un estado en otro remoto. Comprueba el origen compartido.")
                self._tracked = True
        return found

    def _upstream(self):
        result = self._run("ls-remote", "--exit-code", "--refs", self.remote, REF)
        if result.returncode == 2:
            return None
        if result.returncode or len(result.stdout.splitlines()) != 1:
            raise StoreError("No se pudo comprobar la rama remota team-state.")
        oid, _, ref = result.stdout.rstrip().partition(b"\t")
        if ref != REF.encode() or not OID.fullmatch(oid.decode("ascii")):
            raise StoreError("La referencia remota de estado es inválida.")
        return oid.decode("ascii")

    def _check(self, state):
        if (not isinstance(state, dict) or state.get("kind") != "ai-dot-team-kit"
                or type(state.get("schema")) is not int or state["schema"] != 1
                or "remote" not in state or state["remote"] != self.remote):
            raise StoreError("La rama no pertenece al kit, usa otro esquema o tiene otro remoto.")

    def _read(self, oid):
        result = self._run("cat-file", "blob", f"{oid}:{STATE}")
        if self.remote and (result.returncode or not self._tracked):
            # Track the shared branch even in a fresh, single-branch clone. A later
            # command without --remote must not accidentally start a local pilot.
            tracking = f"refs/remotes/{self.remote}/team-state"
            self._git("fetch", "--no-tags", "--no-write-fetch-head", "--no-auto-maintenance",
                      "--no-recurse-submodules", "--refmap=", self.remote, f"{REF}:{tracking}")
            # Read exactly the advertised snapshot; the CAS guards against a race.
            result = self._run("cat-file", "blob", f"{oid}:{STATE}")
        if result.returncode:
            raise StoreError("team-state carece de .team/state.json. No se sobrescribirá.")
        try:
            state = json.loads(result.stdout.decode("utf-8"))
        except (ValueError, RecursionError) as err:
            raise StoreError("El estado compartido está dañado.") from err
        self._check(state)
        self._validated = oid
        return state

    def load(self) -> tuple[str | None, dict | None]:
        local = self._local()
        oid = self._upstream() if self.remote else local
        return (oid, self._read(oid)) if oid else (None, None)

    def views_match(self, oid, views):
        if oid != self._validated or views.keys() != VIEWS:
            return False
        return all(self._git("cat-file", "blob", f"{oid}:{path}") == body.encode("utf-8")
                   for path, body in views.items())

    def _tree(self, base, patch, mode):
        # Preserve unrelated names byte for byte, including non-UTF-8 paths.
        entries = {}
        if base:
            for row in self._git("ls-tree", "-z", base).split(b"\0"):
                if row:
                    info, name = row.split(b"\t", 1)
                    entries[name] = info
        for name, oid in patch.items():
            if name in entries and not entries[name].startswith(mode + b" "):
                raise StoreError("Una ruta reservada del kit es un enlace o tiene un tipo inesperado.")
            entries[name] = mode + b" " + oid
        records = b"".join(info + b"\t" + name + b"\0" for name, info in entries.items())
        return self._git("mktree", "-z", data=records).strip()

    def _commit(self, expected, files, message):
        # Batch the hashes and bypass clean filters, attributes and the user's index.
        with tempfile.TemporaryDirectory(prefix="dotkit-") as tmp:
            paths = []
            for i, content in enumerate(files.values()):
                path = Path(tmp) / str(i)
                path.write_bytes(content.encode("utf-8"))
                paths.append(str(path))
            hashes = self._git("hash-object", "-w", "--no-filters", "--", *paths).splitlines()
        patch = {name.split("/")[1].encode(): oid for name, oid in zip(files, hashes, strict=True)}
        team = self._tree(f"{expected}:.team" if expected else None, patch, b"100644 blob")
        tree = self._tree(expected, {b".team": team}, b"040000 tree")
        parents = ["-p", expected] if expected else []
        # Unique proposals also distinguish simultaneous, byte-identical claims.
        body = f"{message.strip()}\n\nDotkit-CAS: {uuid4().hex}\n".encode()
        return self._git("commit-tree", tree.decode(), *parents, data=body).strip().decode("ascii")

    def save(self, expected: str | None, state: dict, views: dict[str, str], message: str) -> str:
        self._check(state)
        if (expected is not None and (not isinstance(expected, str) or not OID.fullmatch(expected))
                or not isinstance(views, dict) or views.keys() - VIEWS
                or not all(isinstance(v, str) for v in views.values())):
            raise StoreError("Versión o vistas de estado inválidas.")
        local = self._local()
        if not self.remote:
            if local != expected:
                raise Conflict("Ha cambiado el estado local.")
            if b"branch " + REF.encode() in self._git("worktree", "list", "--porcelain", "-z").split(b"\0"):
                raise StoreError("Cambia de rama en el worktree que tiene team-state abierto.")
        if expected is not None and self._validated != expected:
            self._read(expected)
        payload = json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        oid = self._commit(expected, {STATE: payload + "\n", **views}, message)
        if self.remote:
            result = self._run("-c", f"remote.{self.remote}.mirror=false", "-c", "push.followTags=false",
                               "push", "--porcelain", "--recurse-submodules=no",
                               f"--force-with-lease={REF}:{expected or ''}", self.remote, f"{oid}:{REF}")
        else:
            result = self._run("update-ref", "--no-deref", REF, oid, expected or "0" * len(oid))
        if result.returncode:
            actual = self._upstream() if self.remote else self._local()
            if actual == oid:
                return oid
            if actual != expected:
                raise Conflict("Otro participante actualizó el estado. Vuelve a leerlo.")
            raise StoreError("Git rechazó la escritura. Comprueba permisos, bloqueos y protección de rama.")
        self._validated = oid
        return oid
