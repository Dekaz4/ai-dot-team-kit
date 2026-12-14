"""The split view reads only committed project files and checks from that revision."""
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest

from dotchat import webapp
from dotchat.changes import change_data
from dotchat.gitops import MAX_SOURCE_BYTES, git
from tests.test_paperclip_hermes import _init_git_repo


class ChangesTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory())) / "repo"
        self.base = _init_git_repo(self.repo)
        self.pc = {}
        self.room = SimpleNamespace(root=self.repo, engine=lambda: "paperclip", d={"paperclip": self.pc})

    def commit(self, title="Update"):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-m", title)
        return git(self.repo, "rev-parse", "HEAD")

    def test_http_reads_commit_not_working_copy_and_protects_session(self):
        (self.repo / "other.py").write_text("VALUE = 2\n")
        new = self.commit()
        (self.repo / "other.py").write_text("VALUE = 3\n")
        backend = SimpleNamespace(db=SimpleNamespace(rooms={"project": self.room}), token="test",
                                  lock=threading.Lock(), _cached_room_state=lambda r: ({"target": "main"}, {}))
        server = self.enterContext(webapp._DesktopHTTPServer(
            ("127.0.0.1", 0), webapp.make_handler(backend, lambda _: "")))
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)
        conn = HTTPConnection(*server.server_address, timeout=10)
        self.addCleanup(conn.close)
        for token, status in (("", 403), ("test", 200)):
            conn.request("GET", "/api/changes?room_id=project", headers={"X-DotChat-Token": token})
            response = conn.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, status, payload)
        self.assertEqual(payload["sha"], new)
        self.assertEqual(payload["base"], self.base)
        self.assertEqual(payload["files"][0], {"path": "other.py", "changed": True})
        self.assertEqual(payload["content"].splitlines(), ["VALUE = 2"])
        self.assertIn("-VALUE = 1", payload["diff"])
        self.assertIn("+VALUE = 2", payload["diff"])
        self.assertEqual(payload["tests"], [])
        self.assertFalse(change_data(self.room, "main", path="app.py")["diff"])

    def test_first_commit_deletion_pinned_history_and_foreign_branch(self):
        before = change_data(self.room, "main", path="app.py")
        self.assertEqual(before["base"], "")
        self.assertIn("+def greet", before["diff"])
        (self.repo / "app.py").unlink()
        self.commit()
        deleted = change_data(self.room, "main", path="app.py")
        self.assertIn("-def greet", deleted["diff"])
        self.assertEqual(deleted["content"], "")
        previous = change_data(self.room, "main", path="app.py", pin_sha=self.base)
        self.assertEqual(previous["origin"], "pinned")
        self.assertEqual(previous["content"], before["content"])
        git(self.repo, "checkout", "-b", "unrelated")
        (self.repo / "private.py").write_text("x = 0")
        foreign = self.commit()
        for bad in (foreign, "HEAD", self.base[:10], "--help"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                change_data(self.room, "main", pin_sha=bad)

    def test_only_checks_and_approval_for_the_selected_delivery(self):
        git(self.repo, "checkout", "-b", "work")
        (self.repo / "app.py").write_text("x = 1\n")
        sha = self.commit()
        report = {"ok": True, "tested": True, "checks": ["py_compile:app.py", "node-skip:file.js"],
                  "stdout": "not for display"}
        self.pc["active_task"] = {
            "head_sha": sha, "state": "ready", "approved_sha": sha,
            "deliveries": [{"sha": sha, "path": "app.py", "tests": report}],
            "approvals": [{"sha": sha, "decision": "approve", "reviewer_name": "Brais"}],
        }
        data = change_data(self.room, "main")
        self.assertEqual((data["origin"], data["sha"], data["reviewer"]), ("delivery", sha, "Brais"))
        self.assertEqual([row["status"] for row in data["tests"]], ["passed", "unknown"])
        self.assertNotIn("not for display", json.dumps(data))
        previous = change_data(self.room, "main", pin_sha=self.base)
        self.assertEqual((previous["reviewer"], previous["tests"]), ("", []))
        self.pc["history"] = [self.pc.pop("active_task")]
        report.update(tested=False, summary="Solo estática")
        self.assertEqual(change_data(self.room, "main", pin_sha=sha)["tests"][0]["status"], "unknown")
        report["sha"] = self.base
        self.assertEqual(change_data(self.room, "main", pin_sha=sha)["tests"], [])

    def test_starter_checks_follow_the_original_commit_in_linked_worktree(self):
        project = {"sha": self.base, "status": "verified",
                   "tests": {"ok": True, "summary": "Inventario comprobado"}}
        self.room.d["studio_project"] = project
        self.room.root = self.repo.parent / "linked"
        git(self.repo, "worktree", "add", "--detach", str(self.room.root), self.base)
        (self.repo / "app.py").write_text("v = 2\n")
        self.commit()
        self.assertEqual(change_data(self.room, "main")["tests"], [])
        data = change_data(self.room, "main", pin_sha=self.base)
        self.assertEqual(data["tests"], [{"name": "Inventario comprobado", "status": "passed"}])
        project.update(status="pending", tests={"ok": False, "summary": "Pendiente"})
        data = change_data(self.room, "main", pin_sha=self.base)
        self.assertEqual(data["tests"][0]["status"], "unknown")

    def test_requested_change_remains_accessible_beyond_file_limit(self):
        for i in range(260):
            (self.repo / f"file_{i:03}.py").write_text(f"value = {i}\n")
        self.commit()
        data = change_data(self.room, "main", path="file_259.py")
        self.assertLessEqual(len(data["files"]), 250)
        self.assertIn({"path": "file_259.py", "changed": True}, data["files"])
        self.assertIn("+value = 259", data["diff"])

    def test_rejects_sensitive_names_and_contents_including_removed_lines(self):
        fake_key = "nvapi-" + "0" * 24
        (self.repo / "app.py").write_text(fake_key)
        (self.repo / "big.py").write_bytes(b"x" * (MAX_SOURCE_BYTES + 1))
        (self.repo / "api-key.txt").write_text(fake_key)
        (self.repo / "README.md").write_text("Overview")
        (self.repo / "view.js").write_text("const view = 1")
        self.commit(fake_key)
        self.assertEqual(change_data(self.room, "main")["path"], "view.js")
        data = change_data(self.room, "main", path="app.py")
        self.assertNotIn(fake_key, json.dumps(data))
        self.assertTrue(data["detail"])
        self.assertNotIn("api-key.txt", json.dumps(data["files"]))
        self.assertNotIn("big.py", json.dumps(data["files"]))
        for bad in ("api-key.txt", ".env", "../app.py"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                change_data(self.room, "main", path=bad)
        (self.repo / "app.py").write_text("x = 1\n")
        self.commit()
        data = change_data(self.room, "main", path="app.py")
        self.assertTrue(data["detail"])
        self.assertNotIn(fake_key, json.dumps(data))
