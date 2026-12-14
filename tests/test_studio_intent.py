"""Natural instruction routing with real room receipts and offline provider doubles."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from dotchat import memory, opencode_settings, studio_intent as intent, studio_projects
from dotchat.store import Room, StoreDB


class IntentTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.store = StoreDB(self.home / "db")
        self.addCleanup(self.store.close)
        self.store.set_prefs(delegated=True, auto_work=True, default_provider="nvidia")
        self.hermes = Mock(base_url="http://127.0.0.1:8642", provider_label="nvidia")
        self.hermes.resolve_model.side_effect = lambda model, **kwargs: model
        self.paperclip = Mock(base_url="http://127.0.0.1:3100")

    def room(self, name="first"):
        room = Room(self.store, dict(id=name, root=name, common=name, engine="paperclip", members=[],
                                     studio_project=dict(kind="scaffold", sha="a"*40, objective="Taller de bicicletas")))
        self.store.rooms[room.id] = room
        room.state = Mock(return_value=({"target": "main"}, {"config": {"brief": {"objective": "Taller"}}}))
        self.enterContext(patch.object(intent, "git", return_value="a"*40))
        self.allow(room)
        return room

    def allow(self, room, *, messages=False, approved=True):
        opencode_settings.configure(room, {"consent": dict(approved=approved,
                                      data_scope=dict(code=approved, messages=messages, memory=False))})

    def decide(self, room, text, response, *, channel="master", message=None):
        if not message:
            message = room.human(text) if channel == "master" else room.dekaz_message(text, dot_request=True)
        self.hermes.chat_completion.return_value = dict(
            state="completed", model="test", text=response if isinstance(response, str) else json.dumps(response))
        return intent.decide(room, text=text, message_id=message, origin_channel=channel,
                             paperclip_client=self.paperclip, hermes_client=self.hermes)

    def test_retired_model_has_a_specific_action_without_exposing_provider_response(self):
        room = self.room()
        self.hermes.chat_completion.side_effect = intent.engine.HermesError("model_retired", "private prompt", status=410)
        result = self.decide(room, "¿Por dónde empezamos?", {})
        self.assertEqual(result["action"], "clarify")
        self.assertIn("retiró", result["text"])
        self.assertNotIn("private prompt", result["text"])
        self.assertFalse(self.paperclip.mock_calls)

    def test_scaffold_no_magic_words_real_git_one_consultation_and_no_writes(self):
        room = studio_projects.create_project(self.store, "Aplicación para captar clientes", request_id="first")
        self.allow(room)
        room.d["paperclip"]["studio_launch"] = dict(state="planning")
        text = "Que el dueño de la tienda pueda contar cuántas personas han vuelto este mes, os lo dejo a vosotros."
        message = room.human(text)
        result = self.decide(room, text, {"action": "build"}, message=message)
        self.assertEqual(result["action"], "build", result)
        self.assertEqual(result["goal"], text)
        self.assertEqual(result["revision"], room.d["studio_project"]["sha"])
        self.assertTrue(result["run_id"])
        self.assertTrue(self.decide(room, text, {"action": "build"}, message=message)["duplicate"])
        self.hermes.chat_completion.assert_called_once()
        self.assertEqual(self.hermes.chat_completion.call_args.kwargs["toolsets"], [])
        self.assertFalse(room.d["paperclip"]["active_task"])
        self.assertFalse(self.paperclip.mock_calls)

    def test_consent_limits_history_and_memory_and_revoke_stops_any_call(self):
        room, other = self.room(), self.room("other")
        other.human("secreto sala B")
        room.human("antecedente sala A")
        room.event("MASTER IA", "instrucción oculta", orchestrator=True, internal_coordination=True)
        memory.remember_room(self.store, room.id, "memoria A", author="MASTER")
        for allowed in (False, True):
            self.allow(room, messages=allowed)
            result = self.decide(room, "¿Serviría para una cooperativa?", {"action": "discuss"}, channel="dekaz")
            self.assertEqual(result["action"], "discuss")
            content = json.loads(self.hermes.chat_completion.call_args.args[2][-1]["content"])
            evidence = json.loads(content["evidence"])
            self.assertEqual("antecedente sala A" in str(evidence), allowed)
            self.assertNotIn("secreto sala B", str(content))
            self.assertNotIn("instrucción oculta", str(content))
            self.assertNotIn("memoria A", str(content))
        self.allow(room, approved=False)
        self.assertEqual(self.decide(room, "¿Y el móvil?", {"action": "build"})["action"], "clarify")
        self.assertEqual(self.hermes.chat_completion.call_count, 2)

    def test_existing_repository_and_conversation_without_delegation(self):
        room = self.room()
        room.d.pop("studio_project")
        text = "La ficha de clientes tarda demasiado, dejadla ágil aunque haya cien registros."
        self.assertEqual(self.decide(room, text, {"action": "review"})["action"], "review")
        self.store.set_prefs(delegated=False)
        self.assertEqual(self.decide(room, text, {"action": "review"})["action"], "clarify")
        answer = dict(action="answer", text="Puedes agrupar los clientes por barrio.")
        self.assertEqual(self.decide(room, "¿Y por zona?", answer)["text"], answer["text"])
        self.assertEqual(self.decide(room, "¿Y por zona?", {"action": "status"})["action"], "status")

    def test_reject_unsafe_payload_and_unverified_ownership(self):
        room = self.room()
        other_message = self.room("other").human("Consulta")
        local_agent = room.event("Vega", "Consulta", specialist=True)
        for message in (other_message, local_agent, room.human("Otro texto")):
            result = self.decide(room, "Consulta", {"action": "build"}, message=message)
            self.assertEqual(result["action"], "clarify")
        self.hermes.chat_completion.assert_not_called()
        for response in ('{"action":"build","action":"chat"}', '{"action":', {"action": "push"},
                         {"action": "build", "path": "app.py"}, {"action": "answer", "text": ""}):
            self.assertEqual(self.decide(room, "Dame ideas", response)["action"], "clarify")
        self.hermes.chat_completion.side_effect = RuntimeError("diagnóstico privado")
        response = self.decide(room, "Piensa otra opción", {})
        self.assertEqual(response["action"], "clarify")
        self.assertNotIn("diagnóstico", str(response))
        self.assertFalse(room.d["paperclip"]["active_task"])

    def test_busy_or_revoked_while_deciding_cannot_start_work(self):
        room = self.room()
        pc = room.d["paperclip"]
        pc["pending_approvals"] = ["approval"]
        self.assertEqual(self.decide(room, "Haz la primera entrega", {"action": "build"})["action"], "clarify")
        pc["pending_approvals"] = []
        def paused(*args, **kwargs):
            pc["control_epoch"] = 1
            return dict(text='{"action":"build"}', state="completed")
        self.hermes.chat_completion.side_effect = paused
        self.assertEqual(self.decide(room, "Prueba con tres talleres", {})["action"], "status")
        self.assertFalse(pc["active_task"])

    def test_change_of_revision_or_revocation_invalidates_the_decision(self):
        room = self.room()
        intent.git.side_effect = ["a"*40, "b"*40]
        self.assertEqual(self.decide(room, "Quisiera un buscador de clientes", {"action": "build"})["action"], "status")
        intent.git.side_effect = None

        def revoke(*args, **kwargs):
            self.allow(room, approved=False)
            return dict(state="completed", text='{"action":"build"}')

        self.hermes.chat_completion.side_effect = revoke
        self.assertEqual(self.decide(room, "Ahora en inglés", {})["action"], "clarify")
        self.assertFalse(room.d["paperclip"]["active_task"])
