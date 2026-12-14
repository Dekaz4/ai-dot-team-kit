import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dotchat import opencode_settings as settings
from dotchat.store import Room, StoreDB


class PilotSettingsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "private"
        self.store = StoreDB(self.home)
        self.addCleanup(lambda: self.store.close())
        env = patch.dict(os.environ, {"NVIDIA_API_KEY": "synthetic-pilot-key"})
        env.start()
        self.addCleanup(env.stop)
        self.room = self.make_room("first")
        self.task = {"issue_id": "issue-1", "head_sha": "a" * 40, "allowed_paths": ["app.py"]}

    def make_room(self, rid, *, engine="paperclip"):
        data = {"id": rid, "root": "shared-repo", "common": "same-git-dir", "engine": engine,
                "pending": None, "blocked": False, "job": None, "work": None}
        room = Room(self.store, data)
        self.store.rooms[rid] = room
        room.save()
        return room

    def allow(self, **scopes):
        return settings.configure(self.room, {"enabled": True, "consent": {
            "approved": True, "data_scope": {"code": True, **scopes}}})

    def test_independent_repositories_can_enable_workers_without_sharing_consent(self):
        self.allow(memory=True)
        settings.configure(self.room, {"use_hermes": True})
        other = self.make_room("other")
        other.d.update(common="another-git-dir", root="other-project")
        other.save()
        view = settings.configure(other, {"enabled": True, "use_hermes": True})
        self.assertTrue(view["enabled"] and view["use_hermes"])
        self.assertFalse(view["consent"]["approved"])
        self.assertTrue(settings.public_settings(self.room)["consent"]["data_scope"]["memory"])
        other.d["paperclip"]["pending_review"] = {"state": "ready"}
        with self.assertRaisesRegex(ValueError, "cierre"):
            settings.configure(other, {"use_hermes": False})
        other.d["paperclip"]["pending_review"]["state"] = "completed"
        self.assertFalse(settings.configure(other, {"use_hermes": False})["use_hermes"])

    def test_explicit_and_scoped_consent(self):
        settings.configure(self.room, {"enabled": True})
        with self.assertRaisesRegex(ValueError, "Autoriza NVIDIA"):
            settings.execution_settings(self.room, "agent-one")
        with self.assertRaises(ValueError):
            settings.configure(self.room, {"consent": {"approved": "false", "data_scope": {"code": True}}})
        self.allow()
        view = settings.public_settings(self.room)
        self.assertNotIn("synthetic-pilot-key", json.dumps(view) + json.dumps(self.room.d))
        execution = settings.execution_settings(self.room, "agent-one")
        self.assertEqual(execution["data_scope"], {"code": True, "messages": False, "memory": False})
        self.assertEqual(execution["api_key"], "synthetic-pilot-key")
        self.assertTrue(view["has_key"])

    def test_only_one_opted_in_paperclip_room(self):
        other = self.make_room("second")
        classic = self.make_room("classic", engine="dotkit")
        self.allow()
        with self.assertRaisesRegex(ValueError, "otra sala"):
            settings.configure(other, {"enabled": True})
        with self.assertRaisesRegex(ValueError, "Paperclip"):
            settings.configure(classic, {"enabled": True})
        settings.configure(self.room, {"enabled": False})
        settings.configure(other, {"enabled": True})
        self.assertFalse(settings.public_settings(other)["consent"]["approved"])

    def test_model_and_session_survive_reopening_database(self):
        self.allow()
        model = "qwen/example-code"
        settings.configure(self.room, {"agent_models": {"agent-one": model}})
        self.assertEqual(settings.execution_settings(self.room, "agent-one")["model"], model)
        self.assertEqual(settings.execution_settings(self.room, "agent-two")["model"], settings.DEFAULT_MODEL)
        task = self.task
        self.room.d["paperclip"]["active_task"] = task
        settings.remember_session(self.room, task, "agent-one", model, "ses_test", task["head_sha"])
        self.room.save()
        self.store.close()
        self.store = StoreDB(self.home)
        restored = self.store.rooms["first"]
        loaded_task = restored.d["paperclip"]["active_task"]
        self.assertEqual(settings.resume_session(restored, loaded_task, "agent-one", model), "ses_test")
        for field, value in (("issue_id", "another-task"), ("head_sha", "b" * 40), ("allowed_paths", ["new.py"])):
            self.assertIsNone(settings.resume_session(restored, dict(loaded_task, **{field: value}), "agent-one", model))
        self.assertIsNone(settings.resume_session(restored, loaded_task, "agent-two", model))
        self.assertIsNone(settings.resume_session(restored, loaded_task, "agent-one", "vendor/other"))

    def test_revoke_regrant_or_change_scopes_drops_prior_conversation(self):
        self.allow(memory=True)
        model = settings.DEFAULT_MODEL
        settings.remember_session(self.room, self.task, "agent", model, "ses_private", self.task["head_sha"])
        previous = settings.session_scope(self.room)
        self.allow(memory=True)
        self.assertEqual(settings.session_scope(self.room), previous)
        self.allow(memory=False)
        self.assertNotEqual(settings.session_scope(self.room), previous)
        self.allow(memory=True)
        self.assertIsNone(settings.resume_session(self.room, self.task, "agent", model))
        settings.configure(self.room, {"consent": {"approved": False, "data_scope": {}}})
        self.allow(memory=True)
        self.assertIsNone(settings.resume_session(self.room, self.task, "agent", model))

    def test_consent_cannot_be_copied_to_another_room_or_repository(self):
        self.allow()
        other = self.make_room("other")
        for key in ("opencode", "external_provider_consents"):
            other.d[key] = copy.deepcopy(self.room.d[key])
        self.assertFalse(settings.public_settings(other)["consent"]["approved"])
        self.room.d["common"] = "new-repository"
        self.assertFalse(settings.public_settings(self.room)["consent"]["approved"])

    def test_revocation_signals_running_worker_and_persists_paused_state(self):
        from dotchat import opencode_pilot

        self.allow()
        run = {"run_id": "pilot-1", "executor": "opencode"}
        task = dict(self.task, active_run=run, state="running", implementer={"name": "Vega"})
        self.room.d["paperclip"]["active_task"] = task
        worker = opencode_pilot.Worker(self.room, task["issue_id"], run["run_id"])
        with patch.dict(opencode_pilot._workers, {self.room.d["common"]: worker}):
            settings.configure(self.room, {"consent": {"approved": False, "data_scope": {}}})
        self.assertTrue(worker.cancel.is_set())
        self.assertEqual(task["state"], "paused")
        self.assertIn("pilot-1", self.room.d["paperclip"]["revoked_runs"])

    def test_key_uses_windows_vault_or_environment(self):
        if os.name == "nt":
            settings.configure(self.room, {"api_key": "temporary-test-secret"})
            self.assertEqual(settings.nvidia_key(self.store), "temporary-test-secret")
            saved = self.store.db.execute("SELECT value FROM settings WHERE key='cred:nvidia_build:DEFAULT'").fetchone()[0]
            self.assertTrue(saved.startswith("win:"))
            self.assertNotIn("temporary-test-secret", saved)
            settings.configure(self.room, {"clear_key": True})
        else:
            with self.assertRaisesRegex(ValueError, "entorno"):
                settings.configure(self.room, {"api_key": "temporary-test-secret"})
        self.assertEqual(settings.nvidia_key(self.store), "synthetic-pilot-key")

    def test_invalid_settings_preserve_existing_consent(self):
        self.allow()
        original = settings.public_settings(self.room)
        for bad in ({"enabled": "true"}, {"model": "https://other.invalid"}, {"timeout_seconds": -1},
                    {"agent_models": {"agent": "free"}}, {"binary_path": "opencode --arg"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                settings.configure(self.room, bad)
            self.assertEqual(settings.public_settings(self.room), original)


if __name__ == "__main__":
    unittest.main()
