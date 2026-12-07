import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile
from threading import Barrier
import unittest

from dotkit.store import Conflict, Store, StoreError


def git(repo, *args, data=None):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=t@localhost",
         "-c", "commit.gpgsign=false", *args],
        input=data, capture_output=True, check=True,
    ).stdout


def snapshot(remote=None, owner=None):
    return dict(kind="ai-dot-team-kit", schema=1, remote=remote, owner=owner)


class TestStore(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="dot kit ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.repo_at("working")

    def repo_at(self, name):
        git(self.root, "init", "-q", "-b", "main", name)
        return self.root / name

    def shared(self):
        git(self.root, "init", "-q", "--bare", "hub.git")
        second = self.repo_at("second")
        for repo in (self.repo, second):
            url = (self.root / "hub.git").as_posix()
            if os.name == "nt":
                # Invoke Git's native upload/receive-pack over pipes. No MSYS shell,
                # server, network or changes to the user's Git configuration.
                git(repo, "config", "--local", "protocol.ext.allow", "always")
                url = "ext::git %s " + url.replace("%", "%%").replace(" ", "% ")
            git(repo, "remote", "add", "origin", url)
        return second

    def test_roundtrip_no_checkout_and_preserve_other_files(self):
        repo = self.repo
        (repo / "file").write_bytes(b"staged")
        git(repo, "add", "file")
        (repo / "file").write_bytes(b"unstaged")
        index = (repo / ".git" / "index").read_bytes()
        store = Store(repo)
        self.assertEqual(store.load(), (None, None))
        first = store.save(None, snapshot(), {".team/TEAM.md": "Diseño\n"}, "Inicio")
        self.assertEqual(store.load(), (first, snapshot()))
        self.assertEqual(git(repo, "show", "team-state:.team/TEAM.md"), "Diseño\n".encode())
        self.assertEqual(git(repo, "ls-tree", "--name-only", "team-state"), b".team\n")

        # Simulate an unrelated file in the canonical branch.
        blob = git(repo, "hash-object", "-w", "--stdin", data=b"other").strip()
        listing = git(repo, "ls-tree", first) + b"100644 blob " + blob + b"\textra\n"
        tree = git(repo, "mktree", data=listing).strip().decode()
        outside = git(repo, "commit-tree", tree, "-p", first, "-m", "extra").strip().decode()
        git(repo, "update-ref", "refs/heads/team-state", outside, first)

        with self.assertRaises(Conflict):
            store.save(first, snapshot(), {}, "Old")
        final = store.save(outside, snapshot(owner="sistemas"), {".team/BOARD.md": "A"}, "Turno")
        self.assertEqual(git(repo, "show", final + ":extra"), b"other")
        self.assertEqual(git(repo, "show", final + ":.team/TEAM.md"), "Diseño\n".encode())
        self.assertEqual(git(repo, "branch", "--show-current").strip(), b"main")
        self.assertEqual((repo / ".git" / "index").read_bytes(), index)
        self.assertEqual((repo / "file").read_bytes(), b"unstaged")
        self.assertFalse((repo / ".team").exists())

    def test_foreign_branch_is_never_overwritten(self):
        repo = self.repo
        git(repo, "commit", "--allow-empty", "-m", "unrelated")
        git(repo, "branch", "team-state")
        foreign = git(repo, "rev-parse", "team-state").strip().decode()
        store = Store(repo)
        with self.assertRaises(StoreError):
            store.load()
        with self.assertRaises(StoreError):
            store.save(foreign, snapshot(), {}, "Never")
        self.assertEqual(git(repo, "rev-parse", "team-state").strip().decode(), foreign)

    def test_reserved_views_and_mode_are_strict(self):
        store = Store(self.repo)
        for path in ("README.md", ".team/state.json", ".team/../evil", ".team/extra.md"):
            with self.assertRaises(StoreError):
                store.save(None, snapshot(), {path: "ignored"}, "Bad")
        with self.assertRaises(StoreError):
            store.save(None, snapshot("origin"), {}, "Wrong mode")
        with self.assertRaises(StoreError):
            Store(self.repo, "not-configured")
        self.shared()
        state = store.save(None, snapshot(), {}, "Local")
        with self.assertRaises(StoreError):
            Store(self.repo, "origin").load()
        git(self.repo, "switch", "team-state")
        with self.assertRaises(StoreError):
            store.save(state, snapshot(), {}, "Would change HEAD")

    def contention(self, repos, remote):
        left, right = [Store(repo, remote) for repo in repos]
        start = left.save(None, snapshot(remote), {}, "Start")
        self.assertEqual(right.load(), (start, snapshot(remote)))
        if remote:
            with self.assertRaises(StoreError):
                Store(repos[1]).load()
        race = Barrier(2)

        def claim(store, who):
            race.wait(timeout=15)
            try:
                return store.save(start, snapshot(remote, who), {}, "Claim")
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(claim, (left, right), ("A", "B")))
        self.assertEqual(results.count(None), 1)
        winner = "B" if results[0] is None else "A"
        self.assertEqual(left.load(), (results[0] or results[1], snapshot(remote, winner)))
        self.assertEqual(right.load(), left.load())
        with self.assertRaises(Conflict):
            left.save(None, snapshot(remote), {}, "Reinit")
        with self.assertRaises(Conflict):
            right.save(start, snapshot(remote), {}, "Stale")

    def test_local_compare_and_swap(self):
        self.contention((self.repo, self.repo), None)

    def test_shared_compare_and_swap_in_two_clones(self):
        self.contention((self.repo, self.shared()), "origin")
        self.assertFalse((self.repo / ".git" / "FETCH_HEAD").exists())
        with self.assertRaises(StoreError):
            Store(self.repo).load()
        remote_state = git(self.root / "hub.git", "show", "team-state:.team/state.json")
        self.assertEqual(json.loads(remote_state)["remote"], "origin")

    def test_mismatched_push_url_and_unreachable_remote(self):
        self.shared()
        git(self.repo, "remote", "set-url", "--push", "origin", str(self.root / "elsewhere"))
        with self.assertRaises(StoreError):
            Store(self.repo, "origin")
        git(self.repo, "remote", "add", "offline", str(self.root / "absent"))
        with self.assertRaises(StoreError):
            Store(self.repo, "offline").load()


if __name__ == "__main__":
    unittest.main()
