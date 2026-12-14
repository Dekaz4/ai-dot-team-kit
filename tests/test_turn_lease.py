"""Use real Git repositories, independent SQLite stores, and local-only worker doubles."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from dotchat import opencode_executor, opencode_settings, paperclip_engine as engine, turn_lease
from dotchat.gitops import git
from dotchat.paperclip import PaperclipClient, PaperclipError
from dotchat.router import NVIDIA_DEFAULT_MODEL, NVIDIA_SUPER_MODEL
from dotchat.store import StoreDB
from test_paperclip_hermes import MockHermesServer, MockPaperclipServer, _init_git_repo


class CombinedIntegrationTests(unittest.TestCase):
    def test_isolated_cli_delivery_reviewed_by_hermes_and_closed_in_paperclip(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        repo = root / "repo"
        base = _init_git_repo(repo)
        db = StoreDB(root / "state")
        self.addCleanup(db.close)
        board = MockPaperclipServer()
        gateway = MockHermesServer()
        self.addCleanup(board.close)
        self.addCleanup(gateway.close)
        db.set_api_key("paperclip", "", custom_url=board.url)
        db.set_api_key("hermes", gateway.api_key, custom_url=gateway.url)
        room = db.register_or_adopt(repo, attach_starter_team=True)
        room.set_engine("paperclip", {"base_url": board.url, "hermes_url": gateway.url})
        engine._pc(room)["llm_provider"] = "nvidia"
        self.enterContext(patch.dict(os.environ, {"NVIDIA_API_KEY": "fixture"}))
        self.enterContext(patch.object(engine.NvidiaHermesClient, "models",
                                       return_value=[NVIDIA_DEFAULT_MODEL, NVIDIA_SUPER_MODEL]))
        opencode_settings.configure(room, {"enabled": True, "use_hermes": True,
            "consent": {"approved": True, "data_scope": {"code": True, "messages": False, "memory": False}}})
        cli = root / "opencode.py"
        cli.write_text("""
import json, sys
if "--version" in sys.argv:
    print("1.19.6")
    sys.exit(0)
files = json.load(sys.stdin)["archivos_autorizados"]
assert list(files) == ["app.py"]
data = {"changes": [{"path":"app.py","content":files["app.py"].replace(" + name", " + name + '!'")}]}
print(json.dumps({"type":"text","sessionID":"ses_example","part":{"text":json.dumps(data)}}))
print(json.dumps({"type":"step_finish","sessionID":"ses_example","part":{"reason":"stop","tokens":{"input":10,"output":3}}}))
""", encoding="utf-8")
        self.enterContext(patch.object(opencode_executor, "_binary_command",
                                       return_value=[sys.executable, "-I", "-B", str(cli)]))
        self.enterContext(patch.object(opencode_executor, "_check_managed_config"))
        engine.sync_team(room)
        task = engine.submit_request(room, title="Saludo", criteria=["Añadir exclamación"], path="app.py")["task"]
        tests = [sys.executable, "-B", "-m", "unittest", "-v", "test_app.py"]
        result = engine.run_next_turn(room, test_command=tests)
        self.assertTrue(result.get("accepted"), result.get("error"))
        delivery = result["delivery"]
        sha = delivery["sha"]
        self.assertEqual(git(repo, "rev-parse", "main"), base)
        self.assertEqual(git(repo, "rev-list", "--count", base + ".." + task["branch_ref"]), "1")
        self.assertIn("test_greet", delivery["tests"]["stdout"])
        self.assertEqual(gateway.run_calls, 0)
        seen = []

        def review(body):
            seen.append(body)
            return {"state":"completed", "finish_reason":"stop",
                    "text":json.dumps({"decision":"approve", "sha":sha, "text":"Saludo verificado."})}

        gateway.next_response = review
        verdict = engine.run_next_turn(room)["approval"]
        self.assertEqual(verdict["sha"], sha)
        self.assertNotEqual(verdict["reviewer_id"], task["implementer"]["agent_id"])
        self.assertEqual(gateway.run_calls, 1)
        self.assertIn(sha, seen[0]["input"])
        self.assertIn("test_greet", seen[0]["input"])
        self.assertTrue(seen[0]["policy"]["read_only"])
        self.assertFalse(board.runs, "Paperclip must not launch its own inference")
        self.assertEqual(task["turn_history"][verdict["run_id"]]["nvidia_transport"], "hermes")
        # A disconnect after verified integration must not lose the close or repeat Git.
        with patch.object(PaperclipClient, "update_issue", side_effect=PaperclipError("connection", "offline")):
            closed = engine.integrate_delivery(room, sha, test_command=tests)
        self.assertTrue(closed["integrated"] and closed["paperclip_sync_pending"])
        self.assertEqual(git(repo, "rev-parse", "main"), sha)
        self.assertEqual(git(repo, "status", "--porcelain"), "")
        self.assertFalse(turn_lease.occupied(room))
        db.close()
        db = StoreDB(root / "state")
        self.addCleanup(db.close)
        room = db.rooms[room.id]
        self.assertIsNone(engine._pc(room)["active_task"])
        pending, = engine._pc(room)["run_outbox"]
        self.assertEqual(pending["key"], "close:" + sha)
        pending["retry_at"] = 0
        self.assertEqual(engine.reconcile(room)["status"], "idle")
        self.assertEqual(board.issues[task["issue_id"]]["state"], "closed")
        self.assertEqual(engine._pc(room)["run_outbox"], [])
        self.assertEqual(gateway.run_calls, 1)
        self.assertEqual(git(repo, "rev-parse", "main"), sha)


class SharedTurnTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "project"
        sha = _init_git_repo(self.repo)
        db = StoreDB(self.root / "state")
        self.addCleanup(db.close)
        self.room = db.register_or_adopt(self.repo, engine="paperclip")
        self.task = {
            "issue_id": "P-8", "path": "app.py", "title": "Saludo", "criteria": ["Editar saludo"],
            "allowed_paths": ["app.py"], "branch_ref": "refs/heads/paperclip/P-8", "target": "main",
            "base_sha": sha, "head_sha": sha, "phase": "execute", "state": "ready", "attempts": 0,
            "max_attempts": 2, "deliveries": [], "approvals": [], "rejections": [],
            "implementer": {"agent_id": "dev", "profile_id": "backend", "name": "Vega"},
            "reviewer": {"agent_id": "qa", "profile_id": "review", "name": "Lúa"},
        }
        pc = engine._pc(self.room)
        pc.update(active_task=self.task, llm_provider="openai")
        self.room.save()
        self.board = Mock(base_url="http://127.0.0.1:3100")
        self.worker = Mock(base_url="http://127.0.0.1:8642", provider_label="hermes")
        self.clients = {"paperclip_client": self.board, "hermes_client": self.worker}

    def test_two_processes_contending_for_one_common_directory(self):
        script = """
from pathlib import Path
from types import SimpleNamespace
import sys
from dotchat import turn_lease
common, room_id = sys.argv[1:]
room = SimpleNamespace(id=room_id, store=SimpleNamespace(home=Path(common).parent / room_id),
                       d={"common":common})
input()
try:
    turn_lease.claim_task(room, {"issue_id":"P-8"})
except ValueError:
    print("occupied")
else:
    print("claimed")
"""
        with ThreadPoolExecutor(2) as pool:
            def contender(room):
                result = subprocess.run([sys.executable, "-B", "-c", script, self.room.d["common"], room],
                                        input="\n", capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.strip()
            self.assertCountEqual(pool.map(contender, ["one", "two"]), ["occupied", "claimed"])
        self.assertTrue(turn_lease.occupied(self.room))
        with self.assertRaisesRegex(ValueError, "otra sala"):
            engine.run_next_turn(self.room, **self.clients)
        self.worker.start_run.assert_not_called()
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_pause_while_reviewing_and_polling_invalidates_late_approval(self):
        task = self.task
        sha = task["head_sha"]
        git(self.repo, "update-ref", task["branch_ref"], sha)
        task.update(phase="verify", deliveries=[{"sha": sha, "tests": {"ok": True}}])
        for polling in (False, True):
            with self.subTest(polling=polling), ThreadPoolExecutor(2) as pool:
                task.update(state="ready")
                entered, release = threading.Event(), threading.Event()

                def hold(*args, **kwargs):
                    entered.set()
                    release.wait(10)
                    return {"state": "completed", "text": json.dumps({"decision": "approve", "sha": sha})}

                if polling:
                    self.worker.start_run.side_effect = None
                    self.worker.start_run.return_value = {"state": "running", "run_id": "gateway-8"}
                    engine.run_next_turn(self.room, **self.clients)
                    self.worker.get_run.side_effect = hold
                else:
                    self.worker.start_run.side_effect = hold
                future = pool.submit(engine.reconcile if polling else engine.run_next_turn,
                                     self.room, **self.clients)
                try:
                    self.assertTrue(entered.wait(5))
                    self.assertEqual(engine.reconcile(self.room, **self.clients)["status"], "running")
                    paused = pool.submit(engine.pause_task, self.room, **self.clients).result(timeout=2)
                    self.assertTrue(paused["paused"])
                    self.assertIn(paused["revoked_run"], engine._pc(self.room)["revoked_runs"])
                finally:
                    release.set()
                self.assertEqual(future.result(timeout=3)["reason"], "revoked")
                self.assertEqual(task["state"], "paused")
                self.assertEqual(task["approvals"], [])
                self.assertEqual(git(self.repo, "rev-parse", task["branch_ref"]), sha)
        engine.cancel_task(self.room, **self.clients)
        self.assertFalse(turn_lease.occupied(self.room))

    def test_expired_result_cannot_create_a_delivery_or_reset_attempts(self):
        self.worker.start_run.return_value = {"state": "running", "run_id": "gateway-9"}
        result = engine.run_next_turn(self.room, **self.clients)
        run = self.task["active_run"]
        self.assertGreater(run["lease_generation"], 0)
        self.assertGreater(run["lease_expires"], time.time())
        with patch("dotchat.turn_lease.time.time", return_value=run["lease_expires"] + 1):
            late = engine.ingest_run_result(self.room, result["run_id"], {"text": "fake patch"})
        self.assertEqual(late["reason"], "revoked")
        self.assertEqual(self.task["attempts"], 1)
        self.assertEqual(self.task["state"], "paused")
        self.assertEqual(self.task["deliveries"], [])
        self.assertEqual(git(self.repo, "for-each-ref", "--format=%(objectname)", self.task["branch_ref"]), "")

    def test_mutated_scope_invalidates_receipt_before_parsing_patch(self):
        self.worker.start_run.return_value = {"state": "running", "run_id": "gateway-9"}
        result = engine.run_next_turn(self.room, **self.clients)
        self.task["allowed_paths"].append("other.py")
        self.assertEqual(engine.ingest_run_result(self.room, result["run_id"], {})["reason"], "revoked")
        self.assertEqual(self.task["state"], "paused")

    def test_combined_room_uses_record_only_and_preserves_accepted_transport(self):
        pc = engine._pc(self.room)
        pc.update(llm_provider="openrouter", active_task=None)
        opencode_settings.configure(self.room, {"enabled": True, "use_hermes": True,
            "consent": {"approved": True, "data_scope": {"code": True}}})
        pc["active_task"] = self.task
        board, worker = engine.make_clients(self.room)
        self.assertTrue(board.record_only)
        self.assertIsInstance(worker, engine.NvidiaHermesClient)
        self.task["active_run"] = {"provider": "nvidia", "nvidia_transport": "direct"}
        self.assertFalse(engine.room_nvidia_uses_hermes(self.room))
        self.task["active_run"] = None
        pc.update(llm_provider="openai")
        board, worker = engine.make_clients(self.room)
        self.assertTrue(board.record_only)
        self.assertIs(type(worker), engine.HermesClient)
        with patch("dotchat.local_services.studio_gateway_problem", return_value="Conflicto en el puerto 8642"):
            with self.assertRaisesRegex(engine.HermesError, "8642"):
                engine.make_clients(self.room)
            self.assertTrue(engine.make_clients(self.room, inference=False)[0].record_only)

    def test_no_consent_blocks_inference_but_not_health_or_cancellation(self):
        pc = engine._pc(self.room)
        pc["llm_provider"] = "nvidia"
        self.worker.provider_label = "nvidia"
        self.worker.verify.return_value = {"models": [], "capabilities": {}}
        self.board.health.return_value = {}
        self.room.d["studio_project"] = {"status": "ready"}
        with self.assertRaisesRegex(engine.HermesError, "Conexiones"):
            engine.make_clients(self.room, **self.clients)
        self.room.d.pop("studio_project")
        self.room.d["opencode"] = {"enabled": True, "use_hermes": True}
        with self.assertRaisesRegex(engine.HermesError, "Conexiones"):
            engine.make_clients(self.room, **self.clients)
        self.assertTrue(engine.check_health(self.room, **self.clients)["ok"])
        self.assertTrue(engine.cancel_task(self.room, **self.clients)["cancelled"])
        self.worker.start_run.assert_not_called()
        self.assertIsNone(pc["active_task"])


class PaperclipAssignmentTests(unittest.TestCase):
    def test_lost_status_response_read_back_without_second_assignment(self):
        board = PaperclipClient(record_only=True)
        owner = {"id": "P-8", "assigneeAgentId": "qa"}
        with patch.object(board, "update_issue", side_effect=[owner, PaperclipError("timeout", "lost")]) as write, \
                patch.object(board, "get_issue", return_value={**owner, "status": "in_review"}) as read:
            self.assertEqual(board.claim_issue("P-8", "qa", "run-8", "verify")["status"], "in_review")
        self.assertEqual(write.call_count, 2)
        read.assert_called_once_with("P-8")

    def test_conflicting_assignment_blocks_second_update(self):
        board = PaperclipClient(record_only=True)
        with patch.object(board, "update_issue", return_value={"id": "P-8", "assigneeAgentId": "other"}) as write:
            with self.assertRaisesRegex(PaperclipError, "responsable"):
                board.claim_issue("P-8", "qa", "run-8", "verify")
        self.assertEqual(write.call_count, 1)
