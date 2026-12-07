"""Comprobaciones contra objetos Git reales, independientes del informe del agente."""
import os
import re
import subprocess

SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


class Proof:
    def __init__(self, repo, remote, target):
        self.repo = repo
        self.remote = remote
        if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", target) or target == "team-state":
            raise ValueError("Rama de integración inválida")
        self.ref = "refs/heads/" + target
        self.git("check-ref-format", self.ref)

    def git(self, *args):
        env = os.environ.copy()
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                    "GIT_NAMESPACE", "GIT_PREFIX", "GIT_SHALLOW_FILE", "GIT_GRAFT_FILE"):
            env.pop(key, None)
        env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
        proc = subprocess.run(
            ["git", "--no-replace-objects", "-C", str(self.repo), *args],
            env=env,
            capture_output=True, timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode:
            raise ValueError("Git no pudo comprobar " + args[0] + ". Revisa el historial, la rama y el acceso.")
        return proc.stdout.decode("utf-8", "replace").strip()

    def target(self):
        if not self.remote:
            return self.git("rev-parse", "--verify", self.ref + "^{commit}")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", self.remote):
            raise ValueError("Remoto inválido")
        # Resolver el OID desde el remoto. No confiar en una rama de seguimiento antigua.
        line = self.git("ls-remote", "--exit-code", "--refs", self.remote, self.ref)
        oid, ref = line.split()
        if ref != self.ref or not SHA.fullmatch(oid):
            raise ValueError("La referencia de integración es ambigua")
        self.git("fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules", self.remote, oid)
        return self.commit(oid)

    def commit(self, sha):
        if not isinstance(sha, str) or not SHA.fullmatch(sha):
            raise ValueError("Se necesita el SHA completo del commit")
        if self.git("rev-parse", "--verify", sha + "^{commit}") != sha:
            raise ValueError("El SHA debe identificar el commit directamente")
        return sha

    def tree(self, sha):
        return self.git("rev-parse", self.commit(sha) + "^{tree}")

    def delivery(self, previous, sha, base):
        self.commit(sha)
        self.git("merge-base", "--is-ancestor", self.commit(previous), sha)
        tree = self.tree(sha)
        if tree in {self.tree(previous), self.tree(base)}:
            raise ValueError("La entrega debe incluir cambios reales respecto a la anterior y al inicio")
        return tree

    def integrated(self, approved):
        head = self.target()
        self.git("merge-base", "--is-ancestor", self.commit(approved), head)
        if self.tree(head) != self.tree(approved):
            raise ValueError("El contenido integrado difiere de la versión aprobada. Revalida la integración.")
        return head
