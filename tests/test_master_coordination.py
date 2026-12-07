"""Verify that team discussion uses Git evidence and MASTER IA closes the loop."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from demo import fixture, git
from dotchat import paperclip_engine as engine
from dotchat.store import StoreDB
from dotkit.cli import dispatch


class MasterCoordination(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        req = fixture(self.repo)
        req.pop("task")
        dispatch(self.repo, "adopt", req)
        self.db = StoreDB(root / "private")
        self.addCleanup(self.db.close)
        self.room = self.db.register(self.repo)
        self.room.set_engine("paperclip")
        self.room.d["paperclip"].update(team_synced=True, roster_versions=engine._roster_versions(self.room), agent_map={
            "game": {"agent_id": "game", "name": "Berto", "profile_id": "game", "role_kind": "execute",
                     "instructions": "Verifica cuándo termina una oleada.", "requested_model": "gpt-6.2-sol"},
            "review": {"agent_id": "review", "name": "Brais", "profile_id": "review", "role_kind": "verify"},
            "systems": {"agent_id": "systems", "name": "Hugo", "profile_id": "systems", "role_kind": "execute"},
        })
        self.file = self.repo / "Spawner.cs"
        self.file.write_text("public class Spawner { int wave = 1; }\n", encoding="utf-8")
        git(self.repo, "add", "Spawner.cs")
        git(self.repo, "commit", "-qm", "Game source")
        self.revision = git(self.repo, "rev-parse", "HEAD")
        self.file.write_text("this uncommitted content should stay private\n", encoding="utf-8")

    def send(self, first, second, *, auto=True):
        gateway = Mock()
        gateway.start_run.side_effect = [
            {"state": "completed", "text": first},
            {"state": "completed", "text": second},
        ]
        reply = engine.handle_chat_message(
            self.room, text="@equipo Busca mejoras concretas de oleada", author="MASTER",
            team_discussion=True, allow_auto_execute=auto,
            paperclip_client=Mock(), hermes_client=gateway,
        )
        return reply, gateway

    def test_incomplete_debate_reports_status_and_never_chooses_an_arbitrary_file(self):
        with patch.object(engine, "submit_request") as submit:
            res, gateway = self.send("@Hugo, mejoraría OlaQueNoExiste.cs.", "Todavía no tengo evidencia.")
        submit.assert_not_called()
        self.assertEqual([r["agent"] for r in res["replies"]], ["Berto", "Brais"])
        self.assertIsNone(self.room.d["paperclip"].get("active_task"))
        start, end = [e for e in self.room.events() if e.get("author") == "MASTER IA"]
        self.assertEqual(start["evidence"]["kind"], "review_started")
        self.assertEqual(end["evidence"]["kind"], "review_inconclusive")
        self.assertEqual(end["evidence"]["revision"], self.revision)
        call = gateway.start_run.call_args_list[0].args
        self.assertEqual(call[1], "gpt-6.2-sol")
        self.assertIn("Verifica cuándo termina una oleada.", call[2][0]["content"])
        payload = json.loads(call[2][1]["content"])
        self.assertEqual(payload["repo_revision"], self.revision)
        self.assertTrue(any("public class Spawner" in s["content"] for s in payload["repo_evidence"]))
        self.assertNotIn("this uncommitted content", str(payload))

    def test_only_a_grounded_search_can_open_an_improvement(self):
        propose = "En Spawner.cs, línea 1, probaría el límite de la oleada."
        review = "En Spawner.cs, línea 1, haría una prueba de transición de estado."
        with patch.object(engine, "submit_request", return_value={"duplicate": True}) as submit:
            self.send(propose, review, auto=False)
            submit.assert_not_called()
            self.send(propose, review)
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(submit.call_args.kwargs["path"], "Spawner.cs")
