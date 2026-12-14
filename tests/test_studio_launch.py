"""One explicit Studio order, one bound permission, one first milestone."""
import os
import unittest
from unittest.mock import patch

from dotchat import dot_link, opencode_settings, studio_handoff, studio_launch
from tests import test_studio_entry


class Launch(unittest.TestCase):
    post = test_studio_entry.StudioEntry.post

    def setUp(self):
        test_studio_entry.StudioEntry.setUp(self)
        self.db.set_prefs(default_provider="nvidia", delegated=True, auto_work=True)
        self.enterContext(patch.dict(os.environ, {"NVIDIA_API_KEY": "test-key-not-sent"}))
        self.jobs = []
        self.enterContext(patch.object(self.backend, "_enqueue_room_job",
                                       side_effect=lambda rid, job: self.jobs.append((rid, job))))
        self.services = self.enterContext(patch.object(self.backend, "_services_ready", return_value=True))
        self.start = self.enterContext(patch.object(studio_handoff, "start", return_value={
            "action": "submitted", "text": "Alta simulada en Paperclip."}))
        result = self.post("studio/create", text="Aplicación para ganar dinero", request_id="new")
        self.room = self.db.rooms[result["room_id"]]

    def grant(self, room=None, **options):
        return self.post("paperclip/opencode", room_id=(room or self.room).id, action="save",
                         consent=dict(approved=True, data_scope=dict(code=True)), **options)

    def send(self, text, key):
        return self.post("send", room_id=self.room.id, text=text, request_id=key)

    def drain(self):
        while self.jobs:
            self.jobs.pop(0)[1]()

    def test_create_reuse_then_authorize_once(self):
        room = self.room
        launch = self.backend.serialize_room_delta(room)["studio_launch"]
        self.assertEqual((launch["state"], launch["action"]), ("needs_consent", "authorize"))
        self.assertTrue(launch["requested"])
        self.assertFalse(opencode_settings.session_scope(room))
        for key, text in [("same", "Crea un proyecto desde 0 para ganar dinero"),
                          ("here", "quiero que lo hagas en este")]:
            result = self.send(text, key)["studio"]
            self.assertEqual((result["action"], result["room_id"]), ("project_reused", room.id))
        self.assertEqual(len(self.db.rooms), 1)
        self.assertFalse(self.jobs)
        self.services.assert_not_called()
        self.start.assert_not_called()
        self.assertEqual(self.send("Estado", "status")["room"]["studio_state"]["state"], "needs_consent")
        for _ in range(2):
            saved = self.grant(start_project=True)
            self.assertEqual(saved["studio_launch"]["state"], "queued")
            self.assertEqual(saved["settings"]["consent"]["data_scope"],
                             {"code": True, "messages": False, "memory": False})
        self.assertEqual([rid for rid, _ in self.jobs], [room.id])
        self.drain()
        self.send("quiero que lo hagas en este", "here")
        self.grant(start_project=True)
        self.assertFalse(self.jobs)
        self.start.assert_called_once()
        self.assertIs(self.start.call_args.args[0], room)
        self.assertEqual(self.start.call_args.kwargs["origin_channel"], "master")

    def test_existing_duplicate_chosen_by_dekaz_without_inheriting_consent(self):
        room = self.room
        room.d.pop("opencode", None)
        room.d["paperclip"].pop("studio_launch")
        room.save()
        other = self.post("studio/create", text="Crea otro proyecto para ganar dinero", request_id="newer")
        self.assertNotEqual(other["room_id"], room.id)
        text = "quiero que lo hagas en este"
        message = room.dekaz_message(text, request_id="dekaz", dot_request=True)
        result = dot_link.studio_local(room, text, message, "dekaz")
        self.assertEqual(result["studio"]["room_id"], room.id)
        self.assertEqual(result["studio_launch"]["state"], "needs_consent")
        self.assertTrue(room.d["opencode"]["use_hermes"])
        self.start.assert_not_called()
        self.grant()
        self.drain()
        self.start.assert_called_once()
        self.assertEqual(self.start.call_args.kwargs["origin_channel"], "dekaz")
        self.assertFalse(opencode_settings.session_scope(self.db.rooms[other["room_id"]]))

    def test_pause_resume_cancel_and_replayed_order(self):
        self.send("Pausa", "pausa")
        self.assertEqual(self.grant()["studio_launch"]["state"], "paused")
        self.assertFalse(self.jobs)
        self.send("Reanuda", "resume")
        self.assertEqual(len(self.jobs), 1)
        self.send("Cancela", "cancel")
        self.drain()
        self.services.assert_not_called()
        self.start.assert_not_called()
        self.assertEqual(self.grant(start_project=True)["studio_launch"]["state"], "cancelled")
        self.post("studio/create", text="Aplicación para ganar dinero", request_id="new")
        self.assertFalse(self.jobs)
        for _ in range(2):
            self.post("studio/start", room_id=self.room.id, request_id="fresh")
        self.drain()
        self.start.assert_called_once()

    def test_queued_dekaz_order_cannot_revive_a_cancelled_milestone(self):
        message = self.room.dekaz_message("Hazlo aquí", request_id="earlier", dot_request=True)
        self.backend._drive_paperclip_chat_async(
            self.room, text="Hazlo aquí", message_id=message, request_id="earlier",
            origin_channel="dekaz", author="Dekaz", try_orchestrate=True)
        self.assertEqual(len(self.jobs), 1)
        self.send("Cancela", "cancel")
        self.grant()
        self.drain()
        self.assertEqual(studio_launch.projection(self.room)["state"], "cancelled")
        self.start.assert_not_called()
        self.assertEqual(len(self.db.rooms), 1)

    def test_unrelated_chat_explains_pending_permission_without_a_failed_api_call(self):
        self.send("¿Cómo debería diseñar la interfaz?", "question")
        self.drain()
        self.assertEqual(self.room.events()[-1]["evidence"]["kind"], "studio_launch")
        self.assertEqual(studio_launch.projection(self.room)["state"], "needs_consent")
        self.services.assert_not_called()
        self.start.assert_not_called()

    def test_free_form_order_waits_for_permission_and_passes_verbatim_goal_to_team(self):
        instruction = "Mi idea es que un autónomo vea el margen que le quedará. Ocupaos de darle forma."
        self.send(instruction, "free")
        self.assertFalse(self.jobs)
        with patch("dotchat.paperclip_engine.consult_specialist", return_value={
                "run_id": "intent-1", "result": '{"action":"build"}'}) as choose:
            self.grant()
            self.drain()
        choose.assert_called_once()
        self.assertIn(instruction, choose.call_args.kwargs["evidence_text"])
        self.start.assert_called_once()
        self.assertEqual(self.start.call_args.kwargs["instruction"], instruction)

    def test_free_form_question_is_answered_and_never_opens_an_issue(self):
        self.send("El margen y los ingresos, ¿son lo mismo?", "question")
        with patch("dotchat.paperclip_engine.consult_specialist", return_value={
                "run_id": "intent-2", "result": '{"action":"answer","text":"El margen descuenta costes."}'}):
            self.grant()
            self.drain()
        self.start.assert_not_called()
        self.assertEqual(self.room.events()[-1]["text"], "El margen descuenta costes.")
        self.assertFalse(studio_launch.projection(self.room)["requested"])

    def test_changed_authorization_or_restart_never_replay_unconfirmed_work(self):
        self.grant()
        self.post("paperclip/opencode", room_id=self.room.id, action="save",
                  consent=dict(approved=False, data_scope={}))
        self.drain()
        self.start.assert_not_called()
        self.assertEqual(studio_launch.projection(self.room)["action"], "retry")
        self.grant()
        self.assertFalse(self.jobs)
        self.send("Hazlo aquí", "new-order")
        self.assertEqual(len(self.jobs), 1)
        self.room.service_notice("studio:1:0", "Hermes", "starting", "")
        studio_launch.recover(self.room)
        self.assertFalse(self.room.d["paperclip"]["service_waits"])
        self.drain()
        self.start.assert_not_called()
        self.assertEqual(studio_launch.projection(self.room)["state"], "blocked")

    def test_legacy_room_gets_defaults_only_on_explicit_start(self):
        self.room.d.pop("opencode")
        self.room.d["paperclip"].pop("studio_launch")
        self.room.save()
        self.assertEqual(self.backend.serialize_room(self.room)["studio_launch"]["action"], "start")
        self.assertNotIn("opencode", self.room.d)
        self.send("Implementa el primer hito", "prepare")
        self.drain()
        self.assertEqual(studio_launch.projection(self.room)["state"], "needs_consent")
        self.start.assert_not_called()
        self.grant()
        self.drain()
        self.start.assert_called_once()

    def test_retry_after_service_interruption_keeps_the_question(self):
        question = "Solo dime cómo funcionaría, no implementes nada."
        self.send(question, "readonly")
        self.services.return_value = False
        self.grant()
        self.drain()
        self.services.return_value = True
        with patch("dotchat.studio_intent.decide", return_value={"action": "answer", "text": "Sería una web."}) as decision:
            self.post("studio/start", room_id=self.room.id, request_id="retry")
            self.drain()
            self.assertEqual(decision.call_args.kwargs["text"], question)
        self.start.assert_not_called()

    def test_other_repository_and_read_only_instructions_cannot_open_an_issue(self):
        self.send("Haz un commit en https://github.com/otro/repo", "different")
        self.assertEqual(self.room.events()[-1]["evidence"]["kind"], "repository_mismatch")
        self.send("Crea una aplicación para llevar gastos, sin hacer commit", "without")
        self.assertEqual(len(self.db.rooms), 1)
        with patch("dotchat.studio_intent.decide", return_value={"action": "build"}):
            self.grant()
            self.drain()
        self.start.assert_not_called()

    def test_existing_repo_can_receive_a_free_form_order_from_master_or_dekaz(self):
        instruction = "Quiero que el saludo quede bien incluso si escribo espacios antes del nombre"
        repo = test_studio_entry.StudioEntry.source(self)
        with patch("dotchat.paperclip_engine.consult_specialist", return_value={
                "run_id": "intent-3", "result": '{"action":"review"}'}), patch(
                "dotchat.paperclip_engine.handle_chat_message") as team:
            self.post("send", room_id=repo.id, text=instruction, request_id="natural-master")
            self.drain()
            team.assert_called_once()
            self.assertEqual(team.call_args.kwargs["text"], instruction)
            self.assertEqual(team.call_args.kwargs["team_action"], "review")
            self.assertTrue(team.call_args.kwargs["allow_auto_execute"])
            self.assertEqual(team.call_args.kwargs["expected_revision"], self.sha)
            message = repo.dekaz_message(instruction, request_id="natural-dekaz", dot_request=True)
            dot_link.studio_local(repo, instruction, message, "natural-dekaz")
            self.assertEqual(team.call_count, 2)
            self.assertEqual(team.call_args.kwargs["origin_channel"], "dekaz")
            self.assertEqual(team.call_args.kwargs["text"], instruction)
