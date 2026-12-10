import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from dotchat import chat_dialogue, dialogue_runner, master_orchestrator, paperclip_engine, webapp


class StudioChatEvidenceTests(unittest.TestCase):
    def test_brais_prose_and_proposal_with_complete_and_partial_metadata(self):
        prose = "Yo comprobaría el giro del coche manteniendo la tecla pulsada."
        proposal = {"path": "juego.html", "goal": "Comprobar el giro"}
        raw = prose + "\n\n```json\n" + json.dumps({"proposal": proposal, "stance": "agree",
                                                  "memory_note": "solo para Brais"}) + "\n```"
        result = chat_dialogue.parse_dialogue_response(raw)
        self.assertEqual(result["text"], prose)
        self.assertEqual(result["proposal"]["goal"], proposal["goal"])
        self.assertEqual(result["stance"], "agree")
        inline = prose + " " + json.dumps({"proposal": proposal})
        self.assertEqual(chat_dialogue.parse_dialogue_response(inline)["text"], prose)
        incomplete = raw.split('"goal"')[0]
        self.assertEqual(chat_dialogue.visible_chat_partial(incomplete), prose)
        self.assertTrue(chat_dialogue.parse_dialogue_response(incomplete)["incomplete_metadata"])
        self.assertEqual(chat_dialogue.parse_dialogue_response(incomplete)["text"], prose)

        sender = {"id": 13, "author": "Brais", "text": raw, "evidence": {"kind": "chat_reply"}}
        backend = webapp.ChatBackend.__new__(webapp.ChatBackend)
        enriched, reply = backend._enrich_events([sender, {"id": 14, "author": "MASTER", "text": "Sí",
                                                             "reply": 13}], {})
        self.assertEqual(enriched["text"], prose)
        self.assertEqual(reply["quote"]["text"], prose)
        self.assertEqual(enriched["evidence"]["proposal"]["path"], "juego.html")
        self.assertNotIn("solo para Brais", json.dumps(enriched))

    def test_code_and_example_json_are_preserved(self):
        for example in (
            'Ejemplo de uso:\n```js\nconst options = {"proposal": true};\n```',
            'JSON de ejemplo:\n```json\n{"text":"Mensaje de la app"}\n```',
            '{"color":"red","velocity":30}',
        ):
            with self.subTest(example=example):
                self.assertEqual(chat_dialogue.parse_dialogue_response(example)["text"], example)
                self.assertEqual(chat_dialogue.visible_chat_partial(example), example)
        self.assertEqual(chat_dialogue.visible_chat_partial('{"memory_note":"privado", "text":"Ho'), "Ho")

    def test_only_confirmed_run_claims_execution_and_block_clears_live_bubble(self):
        run = {"run_id": "1", "actor_name": "Brais", "phase": "execute", "provider": "openrouter",
               "route_model": "nvidia/example:free", "state": "preparing"}
        task = {"state": "running", "phase": "execute", "active_run": run}
        room = SimpleNamespace(engine=lambda: "paperclip", d={"paperclip": {"active_task": task}})
        backend = webapp.ChatBackend.__new__(webapp.ChatBackend)
        for state in ("preparing", "dispatching", "running"):
            run["state"] = state
            live = backend._live_state(room)
            self.assertFalse(live["confirmed"])
            self.assertNotEqual(live["stage"], "ejecutando…")
            self.assertEqual(live["provider"], "openrouter")
        run["remote_run_id"] = "received-1"
        live = backend._live_state(room)
        self.assertTrue(live["confirmed"])
        self.assertEqual(live["stage"], "ejecutando…")
        run["phase"] = "verify"
        self.assertEqual(backend._live_state(room)["stage"], "revisando…")
        task["state"] = "blocked"
        self.assertFalse(backend._live_state(room)["active"])

    def test_truncated_recovered_chat_cannot_publish_proposal_or_memory(self):
        run = {"run_id": "chat-brais", "state": "pending_recovery", "agent": "Brais"}
        room = Mock(d={"paperclip": {"chat_run": run}})
        client = Mock()
        client.get_run.return_value = {"state": "completed", "finish_reason": "length",
                                       "text": '{"stance":"agree", "proposal":{"path":"app.py"}}'}
        with patch.object(paperclip_engine, "make_clients", return_value=(None, client)), \
                patch.object(paperclip_engine, "record_run_cost") as cost, \
                patch.object(paperclip_engine, "orchestrator_announce") as announce, \
                patch.object(dialogue_runner, "_record_and_emit_chat_reply") as record:
            result = dialogue_runner.reconcile_chat_run(room)
        self.assertEqual(result["status"], "incomplete")
        record.assert_not_called()
        announce.assert_called_once()
        cost.assert_called_once()

    def test_explicit_major_change_approval_is_owner_and_revision_bound(self):
        sha = "a" * 40
        task = {"state": "awaiting_master_approval", "head_sha": sha, "approved_sha": sha}
        room = Mock(d={"name": "Demo", "members": [], "paperclip": {"active_task": task}})
        room.events.return_value = []
        with patch.object(paperclip_engine, "orchestrator_announce"), \
                patch.object(paperclip_engine, "approve_large_change") as approve, \
                patch.object(paperclip_engine, "integrate_delivery"):
            for origin, text in (("master", "sigue"), ("master", "apruebo el cambio bbbbbbb"),
                                 ("dekaz", "apruebo el cambio aaaaaaa")):
                result = master_orchestrator.orchestrate_from_chat(room, text=text, origin_channel=origin)
                self.assertEqual(result["action"], "approval_required")
            approve.assert_not_called()
            result = master_orchestrator.orchestrate_from_chat(room, text="apruebo el cambio aaaaaaa")
            self.assertEqual(result["action"], "integrated_large")
            approve.assert_called_once_with(room, sha, origin_channel="master")
