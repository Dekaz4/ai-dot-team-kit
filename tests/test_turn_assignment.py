import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dotchat import paperclip_engine as engine
from dotchat.hermes import HermesError, OpenRouterFreeClient
from dotchat.paperclip import PaperclipClient, PaperclipError
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import MockPaperclipServer, _init_git_repo


class TurnAssignmentTests(unittest.TestCase):
    def test_assignment_and_profile_rejections_preserve_stage_and_budget(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        repo = Path(temp) / "repo"
        base = _init_git_repo(repo)
        store = StoreDB(Path(temp) / "home")
        self.addCleanup(store.close)
        server = MockPaperclipServer()
        self.addCleanup(server.close)
        coordinator = PaperclipClient(server.url, record_only=True)
        worker = OpenRouterFreeClient("fixture", base_url=server.url)
        self.enterContext(patch.object(worker, "models", return_value=["fixture/worker:free"]))
        room = store.register_or_adopt(repo, project_name="assignment", attach_starter_team=True)
        room.set_engine("paperclip", {"base_url": server.url})
        room.d["paperclip"]["llm_provider"] = "openrouter"
        clients = {"paperclip_client": coordinator, "hermes_client": worker}
        engine.sync_team(room, **clients)
        task = engine.submit_request(room, title="Crea una aplicación", criteria=["Dos opciones"],
                                     path="examples/choices.html", create_path=True, **clients)["task"]
        task.update(creation_stage="minimal", compact_retry=True, attempts=0)
        room.save()
        error = PaperclipError("unknown", "Paperclip devolvió HTTP 422: in_progress issues require an assignee", status=422)
        html = "<!doctype html><html><body><button onclick='this.disabled=true'>Elegir</button></body></html>"
        response = {"state": "completed", "finish_reason": "stop", "text": html, "usage": {"total_tokens": 25}}
        with patch.object(worker, "_call_single_candidate", return_value=response) as inference:
            for operation, exception in (("claim_issue", PaperclipError), ("sync_agent", HermesError)):
                with self.subTest(operation=operation):
                    with patch.object(coordinator, operation, side_effect=error):
                        with self.assertRaises(exception):
                            engine.run_next_turn(room, **clients)
                    inference.assert_not_called()
                    self.assertEqual((task["state"], task["attempts"], task["active_run"]), ("blocked", 0, None))
                    record = list(task["turn_history"].values())[-1]
                    self.assertEqual((record["state"], record["strategy"], record["http_status"]),
                                     ("not_sent", "minimal_compact", 422))
                    self.assertTrue(engine.resume_task(room, paperclip_client=coordinator)["resumed"])
                    self.assertTrue(engine.resume_task(room, paperclip_client=coordinator)["duplicate"])
                    self.assertEqual((task["state"], task["head_sha"], task["last_error"]), ("ready", base, ""))
            accepted = engine.run_next_turn(room, **clients)
            self.assertTrue(accepted["intermediate"])
            inference.assert_called_once()
            self.assertEqual(task["creation_stage"], "expand")
            engine.cancel_task(room, reason="Cancelado por MASTER", **clients)
            with self.assertRaises(ValueError):
                engine.resume_task(room, paperclip_client=coordinator)
            inference.assert_called_once()

    def test_profile_failure_keeps_prior_candidate_receipts(self):
        worker = OpenRouterFreeClient("fixture")
        error = PaperclipError("unknown", "Paperclip 422", status=422)
        with patch.object(worker, "models", return_value=["a:free", "b:free"]), patch.object(
            worker, "_call_single_candidate", side_effect=HermesError("not_found", "retired", status=404)
        ) as send, patch.object(worker, "before_candidate", side_effect=[None, error]):
            with self.assertRaises(HermesError) as failure:
                worker.chat_completion("run", "a:free", [])
        send.assert_called_once()
        self.assertEqual(failure.exception.kind, "profile_sync")
        self.assertEqual([attempt["candidate"] for attempt in failure.exception.candidate_attempts], ["a:free"])
