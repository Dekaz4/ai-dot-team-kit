"""Engine-level permissions, idempotency and recovery of local Paperclip turns."""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from dotchat import opencode_pilot as pilot, opencode_settings as settings, paperclip_engine as engine
from dotchat.gitops import git
from dotchat.store import StoreDB
from test_paperclip_hermes import _init_git_repo


class OpenCodeTurnTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.repo = root / "repo"
        head = _init_git_repo(self.repo)
        self.db = StoreDB(root / "state")
        self.addCleanup(self.db.close)
        self.room = self.db.register_or_adopt(self.repo, engine="paperclip")
        self.task = {
            "issue_id":"PILOT-7", "title":"Cambiar saludo", "criteria":["Conservar hola"],
            "allowed_paths":["app.py"], "path":"app.py", "head_sha":head, "base_sha":head,
            "branch_ref":"refs/heads/paperclip/PILOT-7", "target":"main", "state":"ready",
            "phase":"execute", "attempts":0, "max_attempts":2, "deliveries":[], "rejections":[],
            "implementer":{"agent_id":"dev", "profile_id":"backend", "name":"Vega", "model":"auto"},
            "reviewer":{"agent_id":"qa", "profile_id":"review", "name":"Lúa", "model":"auto"},
        }
        self.pc = engine._pc(self.room)
        self.pc["active_task"] = self.task
        self.room.save()
        key_env = patch.dict(os.environ, {"NVIDIA_API_KEY":"fixture-key"})
        key_env.start()
        self.addCleanup(key_env.stop)
        self.pclient = Mock()
        self.approve()

    def approve(self, approved=True):
        settings.configure(self.room, {"enabled":True, "consent":{"approved":approved,
                           "data_scope":{"code":True, "memory":False, "messages":False}}})

    def step(self):
        return engine.run_next_turn(self.room, paperclip_client=self.pclient, hermes_client=Mock())

    def reply(self, **kw):
        content = kw["files"]["app.py"] + "# revised\n"
        return {"text":json.dumps({"changes":[{"path":"app.py", "content":content}]}),
                "model":kw["model"], "session_id":"ses_fixture", "finish_reason":"stop",
                "usage":{"input_tokens":32, "output_tokens":4}}

    def test_denial_precedes_claim_and_source_read(self):
        self.approve(False)
        with patch.object(pilot, "source") as read, patch.object(pilot.opencode_executor, "run_execute") as run:
            res = self.step()
        self.assertEqual(res["reason"], "opencode_settings")
        self.assertEqual(self.task["attempts"], 0)
        read.assert_not_called()
        run.assert_not_called()
        self.pclient.claim_issue.assert_not_called()

    def test_reuses_session_for_correction_and_rejects_late_remote_callback(self):
        self.task["last_feedback"] = "private-marker"
        with patch.object(pilot.opencode_executor, "run_execute", side_effect=self.reply) as run:
            first = self.step()
            self.assertTrue(first["accepted"], first)
            self.assertNotIn("private-marker", run.call_args.kwargs["prompt"])
            self.assertIsNone(run.call_args.kwargs["session_id"])
            self.assertTrue(self.task["deliveries"][0]["tests"]["ok"])
            self.assertFalse(engine.ingest_run_result(self.room, first["delivery"]["run_id"], {},
                                                      paperclip_client=self.pclient)["accepted"])
            self.task.update(phase="execute", state="ready")
            second = self.step()
            self.assertTrue(second["accepted"], second)
            self.assertEqual(run.call_args.kwargs["session_id"], "ses_fixture")
            self.assertEqual(second["delivery"]["parent_sha"], first["delivery"]["sha"])

    def test_crash_after_ref_update_recovers_single_delivery_without_runner(self):
        with patch.object(pilot.opencode_executor, "run_execute", side_effect=self.reply) as run:
            with patch.object(pilot, "_record", side_effect=RuntimeError("power loss")):
                with self.assertRaises(RuntimeError):
                    self.step()
            self.assertEqual(self.task["deliveries"], [])
            published = git(self.repo, "rev-parse", self.task["branch_ref"])
            self.db.close()
            self.db = StoreDB(Path(self.tmp.name) / "state")
            self.addCleanup(self.db.close)
            self.room = self.db.rooms[self.room.id]
            task = engine._pc(self.room)["active_task"]
            res = engine.reconcile(self.room, paperclip_client=self.pclient)
            self.assertEqual(res["status"], "ready")
            self.assertEqual(task["phase"], "verify")
            self.assertEqual([x["sha"] for x in task["deliveries"]], [published])
            self.assertEqual(git(self.repo, "rev-list", "--count", task["base_sha"] + ".." + published), "1")
            self.assertEqual(run.call_count, 1)

    def reviewed_change(self):
        with patch.object(pilot.opencode_executor, "run_execute", side_effect=self.reply):
            delivery = self.step()["delivery"]
        self.assertEqual(delivery["executor"], "opencode")
        self.task.update(state="approved", phase="close", approved_sha=delivery["sha"])
        self.room.save()
        return delivery["sha"]

    def test_pilot_close_without_delegation_waits_for_master_on_the_reviewed_sha(self):
        self.db.set_prefs(auto_work=True, delegated=False)
        sha = self.reviewed_change()
        base = self.task["base_sha"]
        self.task["master_approved_sha"] = base
        pending = engine.orchestrator_auto_close(self.room, paperclip_client=self.pclient)
        self.assertEqual(pending["state"], "awaiting_integration")
        refused = engine.integrate_delivery(self.room, sha, paperclip_client=self.pclient, origin_channel="dot")
        self.assertFalse(refused["integrated"])
        self.assertEqual(git(self.repo, "rev-parse", "main"), base)
        with self.assertRaises(ValueError):
            engine.integrate_delivery(self.room, base, paperclip_client=self.pclient, origin_channel="master")
        done = engine.integrate_delivery(self.room, sha, paperclip_client=self.pclient, origin_channel="master")
        self.assertTrue(done["integrated"])
        self.assertEqual(git(self.repo, "rev-parse", "main"), sha)

    def test_pilot_close_with_delegation_integrates_reviewed_small_change(self):
        self.db.set_prefs(auto_work=True, delegated=True)
        sha = self.reviewed_change()
        done = engine.orchestrator_auto_close(self.room, paperclip_client=self.pclient)
        self.assertTrue(done["integration"]["integrated"])
        self.assertEqual(git(self.repo, "rev-parse", "main"), sha)

    def test_pause_between_reservation_and_start_preserves_refs(self):
        entered, release = threading.Event(), threading.Event()
        def claim(*args):
            entered.set()
            release.wait(5)
        self.pclient.claim_issue.side_effect = claim
        before = git(self.repo, "show-ref")
        results = []
        with patch.object(pilot.opencode_executor, "run_execute") as run:
            worker = threading.Thread(target=lambda: results.append(self.step()))
            worker.start()
            try:
                self.assertTrue(entered.wait(5))
                paused = engine.pause_task(self.room, paperclip_client=self.pclient)
                self.assertTrue(paused["paused"])
                with self.assertRaises(ValueError):
                    engine.resume_task(self.room, paperclip_client=self.pclient)
            finally:
                release.set()
                worker.join(8)
            run.assert_not_called()
        self.assertEqual(results[0]["reason"], "revoked")
        self.assertEqual(before, git(self.repo, "show-ref"))
        self.assertEqual(self.task["deliveries"], [])
