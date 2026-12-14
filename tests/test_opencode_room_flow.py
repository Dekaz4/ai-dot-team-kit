"""Exercise the room's HTTP controls with actual Git and local Paperclip/Hermes test servers."""
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dotchat import dot_link, webapp
from dotchat.gitops import git
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import MockHermesServer, MockPaperclipServer, _init_git_repo


class OpenCodeRoomFlow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "project"
        self.base = _init_git_repo(self.repo)
        self.pc = MockPaperclipServer()
        self.addCleanup(self.pc.close)
        self.gateway = MockHermesServer()
        self.addCleanup(self.gateway.close)
        self.enterContext(patch.object(dot_link, "LINKS", self.root / "channels"))
        self.enterContext(patch.dict(os.environ, {"NVIDIA_API_KEY": "test-key-not-a-credential"}))
        db = StoreDB(self.root / "data")
        self.addCleanup(db.close)
        room = db.register_or_adopt(self.repo, attach_starter_team=True)
        self.room = room
        db.set_api_key("paperclip", "", custom_url=self.pc.url)
        db.set_api_key("hermes", self.gateway.api_key, custom_url=self.gateway.url)
        room.set_engine("paperclip", {"base_url": self.pc.url, "hermes_url": self.gateway.url})
        with patch.object(webapp.ChatBackend, "_maybe_autostart_services"):
            self.backend = webapp.ChatBackend(db)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), webapp.make_handler(self.backend, None))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.post("/api/paperclip/sync")
        self.post("/api/paperclip/opencode", action="save", enabled=True,
                  model="nvidia/nemotron-3-ultra-550b-a55b",
                  consent={"approved": True, "data_scope": {"code": True, "messages": False, "memory": False}})

    def post(self, endpoint, timeout=30, **body):
        request = Request(f"http://127.0.0.1:{self.server.server_port}{endpoint}",
                          data=json.dumps(dict(room_id=self.room.id, **body)).encode("utf-8"),
                          headers={"Content-Type": "application/json", "X-DotChat-Token": self.backend.token})
        try:
            with urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            raise AssertionError(f"{endpoint} returned {exc.code}: {exc.read().decode('utf-8')}") from exc

    def submit(self):
        self.post("/api/paperclip/submit", title="Add punctuation to greet", path="app.py",
                  criteria=["One exclamation mark after the name"], request_id="pilot-acceptance")

    def proposal(self, **job):
        self.assertEqual(list(job["files"]), ["app.py"])
        text = job["files"]["app.py"]
        changes = [{"path": "app.py", "content": text.replace(" + name", " + name + '!'")}]
        payload = {"changes": changes, "base_sha": self.base, "text": "Updated greet."}
        return {"text": json.dumps(payload), "finish_reason": "stop", "changes": changes,
                "model": job["model"], "session_id": "ses_testpilot001", "usage": {}}

    def submit_from_dot(self):
        self.post("/api/dot/enable")
        self.post("/api/dot/persist")
        self.addCleanup(self.backend.dot_channels[self.room.id].close)
        dot_link.run("encargar", "#app.py Add punctuation to greet", self.room.id, request_id="pilot-acceptance")
        channel = self.backend.dot_channels[self.room.id]
        channel.next_check = 0
        self.assertTrue(channel.poll(self.backend.sv))
        self.assertEqual(dot_link.run("estado", room_id=self.room.id)["motor"], "paperclip")
        self.assertEqual(len(self.pc.issues), 1)

    def test_midot_request_http_execution_independent_review_and_integration(self):
        self.submit_from_dot()
        tests = [sys.executable, "-B", "-m", "unittest", "-v", "test_app.py"]
        with patch("dotchat.opencode_executor.run_execute", side_effect=self.proposal) as executor:
            response = self.post("/api/paperclip/step", test_command=tests)
            self.assertTrue(response["result"]["accepted"], response["result"])
            delivery = response["result"]["delivery"]
            sha = delivery["sha"]
            task = self.room.d["paperclip"]["active_task"]
            self.assertEqual(len(task["deliveries"]), 1)
            self.assertEqual(git(self.repo, "rev-list", "--count", self.base + ".." + task["branch_ref"]), "1")
            self.assertEqual(git(self.repo, "rev-parse", "main"), self.base)
            self.assertIn("test_greet", delivery["tests"]["stdout"])
            self.assertTrue(delivery["tests"]["ok"] and delivery["tests"]["tested"])
            evidence = [e.get("evidence") or {} for e in response["room"]["events"]]
            self.assertTrue(any(e.get("sha") == sha and e.get("test_ref") == delivery["tests"]["summary"]
                                for e in evidence))
            self.assertEqual(self.gateway.run_calls, 0)
            self.gateway.next_response = {"state": "completed", "finish_reason": "stop",
                                           "text": json.dumps({"decision": "approve", "sha": sha,
                                                               "text": "Punctuation verified."})}
            verdict = self.post("/api/paperclip/step")["result"]["approval"]
            self.assertEqual(verdict["sha"], sha)
            self.assertEqual(verdict["reviewer_id"], task["reviewer"]["agent_id"])
            self.assertNotEqual(verdict["reviewer_id"], task["implementer"]["agent_id"])
            executor.assert_called_once()
            self.assertEqual(self.gateway.run_calls, 1)
            result = self.post("/api/paperclip/integrate", sha=sha, test_command=tests)["result"]
        self.assertTrue(result["integrated"], result)
        self.assertEqual(git(self.repo, "rev-parse", "main"), sha)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_revoked_consent_blocks_midot_and_chat_without_starting_a_worker(self):
        self.room.store.set_prefs(auto_work=True, delegated=True)
        self.post("/api/paperclip/opencode", action="save", enabled=True,
                  consent={"approved": False, "data_scope": {"code": False, "messages": False, "memory": False}})
        self.submit_from_dot()
        self.submit()
        self.assertEqual(len(self.pc.issues), 1)
        with patch("dotchat.opencode_executor.run_execute") as runner:
            result = self.post("/api/paperclip/step")["result"]
        runner.assert_not_called()
        self.assertFalse(result["accepted"])
        self.assertFalse(self.room.d["paperclip"]["active_task"].get("deliveries"))
        self.assertFalse(self.pc.runs)
        self.assertEqual(self.gateway.run_calls, 0)
        self.assertEqual(git(self.repo, "rev-parse", "main"), self.base)

    def test_failed_real_test_informs_next_attempt_without_becoming_a_reviewer_rejection(self):
        test_code = ("import os\nimport unittest\nfrom app import greet\n\n"
                     "class Acceptance(unittest.TestCase):\n"
                     "    def test_greeting_one_exclamation(self):\n"
                     "        self.assertEqual(greet('Vega'), 'hola Vega!')\n"
                     "    def test_process_has_no_provider_key(self):\n"
                     "        self.assertFalse('NVIDIA_API_KEY' in os.environ)\n")
        (self.repo / "test_app.py").write_text(test_code, encoding="utf-8")
        git(self.repo, "add", "test_app.py")
        git(self.repo, "commit", "-m", "Specify the greeting acceptance test")
        self.base = git(self.repo, "rev-parse", "HEAD")
        self.submit()
        tests = [sys.executable, "-B", "-m", "unittest", "-v", "test_app.py"]
        prompts = []

        def attempts(**job):
            prompts.append(job["prompt"])
            response = self.proposal(**job)
            if len(prompts) == 1:
                change = response["changes"][0]
                change["content"] = change["content"].replace("'!'", "'!!'")
                payload = json.loads(response["text"])
                payload["changes"] = response["changes"]
                response["text"] = json.dumps(payload)
            return response

        with patch("dotchat.opencode_executor.run_execute", side_effect=attempts):
            first = self.post("/api/paperclip/step", test_command=tests)
            self.assertFalse(first["result"]["accepted"])
            task = self.room.d["paperclip"]["active_task"]
            issue = task["issue_id"]
            self.assertEqual(task["state"], "retry_pending")
            self.assertFalse(task.get("deliveries"))
            self.assertFalse(task.get("rejections"))
            self.assertEqual(git(self.repo, "for-each-ref", "--format=%(objectname)", task["branch_ref"]), "")
            self.assertIn("test_greeting_one_exclamation", json.dumps(first["room"]["events"]))
            second = self.post("/api/paperclip/step", test_command=tests)["result"]
        self.assertTrue(second["accepted"], second)
        self.assertEqual(task["issue_id"], issue)
        self.assertEqual(len(task["deliveries"]), 1)
        self.assertEqual(task["phase"], "verify")
        self.assertEqual(len(prompts), 2)
        self.assertIn("test_greeting_one_exclamation", prompts[1])
        self.assertNotIn(os.environ["NVIDIA_API_KEY"], prompts[1])
        self.assertIn("test_process_has_no_provider_key", second["delivery"]["tests"]["stdout"])
        self.assertTrue(second["delivery"]["tests"]["ok"])
        self.assertEqual(self.gateway.run_calls, 0)
        self.assertEqual(git(self.repo, "rev-list", "--count", self.base + ".." + task["branch_ref"]), "1")

    def assert_revoked(self, step, pause_result, state_sha):
        self.assertFalse(step["result"].get("accepted", False), step["result"])
        task = self.room.d["paperclip"]["active_task"]
        self.assertEqual(task["state"], "paused")
        self.assertFalse(task.get("deliveries"))
        self.assertTrue(self.room.d["paperclip"]["revoked_runs"])
        self.assertEqual(git(self.repo, "rev-parse", "refs/heads/main"), self.base)
        self.assertEqual(git(self.repo, "for-each-ref", "--format=%(objectname)", task["branch_ref"]), "")
        self.assertEqual(git(self.repo, "rev-parse", "team-state"), state_sha)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertIn("room", pause_result)

    def test_stop_returns_before_executor_releases_a_late_result(self):
        self.submit()
        state_sha = git(self.repo, "rev-parse", "team-state")
        editing, release = threading.Event(), threading.Event()

        def held_proposal(**job):
            editing.set()
            self.assertTrue(release.wait(30))
            self.assertTrue(job["cancel_event"].is_set())
            return self.proposal(**job)

        with patch("dotchat.opencode_executor.run_execute", side_effect=held_proposal), ThreadPoolExecutor(1) as pool:
            step = pool.submit(self.post, "/api/paperclip/step")
            try:
                self.assertTrue(editing.wait(20))
                paused = self.post("/api/stop", action="stop", timeout=8)
                self.assertFalse(step.done())
            finally:
                release.set()
            self.assert_revoked(step.result(timeout=12), paused, state_sha)

    def test_pause_returns_while_isolated_candidate_test_is_running(self):
        self.submit()
        state_sha = git(self.repo, "rev-parse", "team-state")
        entered, release = self.root / "testing", self.root / "finish"
        # A grandchild owns the socket. The port becoming available proves that the
        # whole process tree exited even if a parent could return a revoked receipt.
        hold_port = ("from pathlib import Path\nimport socket,sys,time\n"
                     "s=socket.socket(); s.bind(('127.0.0.1',0)); s.listen()\n"
                     "Path(sys.argv[1]).write_text(str(s.getsockname()[1]))\n"
                     "deadline=time.monotonic()+35\n"
                     "while not Path(sys.argv[2]).exists() and time.monotonic()<deadline: time.sleep(0.05)")
        command = [sys.executable, "-I", "-B", "-c",
                   "import subprocess,sys; sys.exit(subprocess.call([sys.executable,'-I','-c',*sys.argv[1:]]))",
                   hold_port, str(entered), str(release)]
        with patch("dotchat.opencode_executor.run_execute", side_effect=self.proposal), ThreadPoolExecutor(1) as pool:
            step = pool.submit(self.post, "/api/paperclip/step", test_command=command, timeout=60)
            try:
                deadline = time.monotonic() + 30
                while not entered.exists() and not step.done() and time.monotonic() < deadline:
                    time.sleep(0.05)
                if step.done():
                    self.fail(f"Turn completed before its candidate test: {step.result()['result']}")
                self.assertTrue(entered.exists(), "The isolated test did not start")
                paused = self.post("/api/paperclip/pause", timeout=8)
                self.assertTrue(paused["result"]["paused"])
                self.assert_revoked(step.result(timeout=10), paused, state_sha)
                with socket.socket() as reclaimed:
                    reclaimed.bind(("127.0.0.1", int(entered.read_text())))
            finally:
                release.touch()
