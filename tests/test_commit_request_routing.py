import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from dotchat import github, master_orchestrator as routing, paperclip_engine as engine


ORDER = "@equipo haced una aportacion a este proyecto https://github.com/Dekaz4/ai-dot-team-kit y haced un commit"


class CommitRequestRoutingTests(unittest.TestCase):
    def test_explicit_order_and_discussion_are_distinct(self):
        for text in (ORDER, "Haz un commit", "Por favor, cread el commit.", "Corregid el fallo y después haz un commit."):
            with self.subTest(text=text):
                self.assertTrue(routing.requests_commit(text))
        for text in ("@equipo revisad el último commit", "¿Cómo hago un commit?", "Explica cómo hacer un commit",
                     "Revisad la propuesta, sin hacer un commit.", "No hagáis commit.", "Ya hice un commit."):
            with self.subTest(text=text):
                self.assertFalse(routing.requests_commit(text))
        self.assertTrue(routing.forbids_commit("Buscad mejoras, pero no hagáis ningún commit."))
        self.assertFalse(routing.forbids_commit("Haz un commit sin hacer push."))

    def test_github_target_is_resolved_locally_and_mismatch_is_visible(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            room = SimpleNamespace(root=root, id="sala")
            with patch.object(engine, "orchestrator_announce", return_value=19) as announce, \
                    patch.object(github, "_api", side_effect=AssertionError("unexpected network call")):
                self.assertEqual(routing.check_commit_target(room, ORDER, 17)["action"], "repository_mismatch")
                subprocess.run(["git", "-C", str(root), "remote", "add", "origin",
                                "git@github.com:dekaz4/AI-dot-team-kit.git"], check=True)
                self.assertIsNone(routing.check_commit_target(room, ORDER, 18))
                other = ORDER.replace("Dekaz4/ai-dot-team-kit", "otro/proyecto")
                self.assertEqual(routing.check_commit_target(room, other, 20)["event_id"], 19)
                evidence = announce.call_args.kwargs["evidence"]
                self.assertEqual(evidence["requested"], ["otro/proyecto"])
                self.assertEqual(evidence["linked"], "dekaz4/AI-dot-team-kit")
                self.assertEqual(announce.call_count, 2)

    def test_existing_task_owns_project_when_another_commit_is_requested(self):
        task = {"title": "Probar el saludo", "issue_id": "P-8", "state": "running"}
        room = SimpleNamespace(id="sala", d={"paperclip": {}})
        with patch.object(engine, "_pc", return_value={}), \
                patch.object(engine, "_active_repo_task", return_value=(room, task)), \
                patch.object(engine, "orchestrator_announce", return_value=21), \
                patch.object(engine, "submit_request", side_effect=AssertionError("duplicate task")):
            result = routing.orchestrate_from_chat(room, text="Haz un commit", message_id=19)
            self.assertEqual(result["action"], "already_running")
