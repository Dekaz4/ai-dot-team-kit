"""One local preference, separate repository-bound grants, no network requests."""
import os
import unittest
from unittest.mock import patch

from dotchat import memory, opencode_settings as settings, studio_handoff, studio_launch, studio_projects
from tests import test_studio_entry


class StudioNvidiaDefault(unittest.TestCase):
    post = test_studio_entry.StudioEntry.post
    source = test_studio_entry.StudioEntry.source

    def setUp(self):
        test_studio_entry.StudioEntry.setUp(self)
        self.db.set_prefs(default_provider="nvidia", delegated=True, auto_work=True)
        self.enterContext(patch.dict(os.environ, {"NVIDIA_API_KEY": "synthetic-only"}))
        self.jobs = []
        self.enterContext(patch.object(self.backend, "_enqueue_room_job",
                                       side_effect=lambda rid, job: self.jobs.append((rid, job))))
        self.start = self.enterContext(patch.object(studio_handoff, "start", return_value={
            "action": "submitted", "text": "Alta simulada."}))
        self.services = self.enterContext(patch.object(self.backend, "_services_ready", return_value=True))

    def test_creation_grants_every_scope_and_queues_once_without_a_second_message(self):
        before = self.db.get_prefs()
        self.assertIs(before["studio_nvidia_default"], False)
        result = self.post("prefs", studio_nvidia_default=True)
        self.assertEqual(result, {"prefs": {**before, "studio_nvidia_default": True}})
        request = dict(text="Aplicación para comparar presupuestos de reformas", request_id="first")
        response = self.post("studio/create", **request)
        room = self.db.rooms[response["room_id"]]
        self.assertEqual(studio_launch.projection(room)["state"], "queued")
        self.assertEqual(settings.public_settings(room)["consent"], dict(
            approved=True, data_scope=dict(code=True, messages=True, memory=True)))
        self.assertTrue(all(memory.provider_scope_allows(room, key) for key in ("code", "messages", "memory")))
        self.assertFalse(any("Falta tu permiso" in event["text"] for event in room.events()))
        self.assertEqual(self.post("studio/create", **request), response)
        self.assertEqual([rid for rid, _ in self.jobs], [room.id])
        with patch.object(self.backend, "_start_studio_services") as wake:
            self.jobs.pop()[1]()
            wake.assert_called_once_with(room)
        self.start.assert_called_once()
        self.services.assert_called_once()

    def test_each_local_project_has_its_own_scope_revocation_and_memory(self):
        self.db.set_prefs(studio_nvidia_default=True)
        one = studio_projects.create_project(self.db, "Aplicación de presupuestos", request_id="one")
        memory.remember_room(self.db, one.id, "Solo en la sala de origen", author="MASTER", kind="note")
        two = studio_projects.create_project(self.db, "Aplicación de reservas", source_room=one, request_id="two")
        self.assertTrue(settings.session_scope(one) and settings.session_scope(two))
        self.assertNotEqual(settings.session_scope(one), settings.session_scope(two))
        self.assertNotIn("Solo en la sala de origen", str(memory.build_context_bundle(self.db, two.id, "Noa")))
        self.db.set_prefs(studio_nvidia_default=False)
        self.assertTrue(settings.public_settings(two)["consent"]["approved"])
        settings.configure(two, dict(consent=dict(approved=False, data_scope={})))
        self.db.set_prefs(studio_nvidia_default=True)
        self.assertFalse(settings.apply_studio_defaults(two, one, newly_created=True))
        self.assertFalse(settings.public_settings(two)["consent"]["approved"])
        self.assertFalse(memory.provider_scope_allows(two, "memory"))
        self.assertTrue(settings.public_settings(one)["consent"]["approved"])
        with patch.dict(one.d, common="different-repo"):
            self.assertFalse(settings.session_scope(one))

    def test_toggle_cannot_approve_an_existing_room_or_imported_repository(self):
        old = self.post("studio/create", text="Aplicación para ganar dinero", request_id="old")
        room = self.db.rooms[old["room_id"]]
        self.assertEqual(studio_launch.projection(room)["state"], "needs_consent")
        self.post("prefs", studio_nvidia_default=True)
        self.assertFalse(settings.session_scope(room))
        self.assertFalse(settings.session_scope(self.source()))
        self.assertFalse(self.jobs)
        self.post("prefs", studio_nvidia_default=False)
        other = self.post("studio/create", text="Aplicación para reservar pistas", request_id="new")
        self.assertFalse(settings.session_scope(self.db.rooms[other["room_id"]]))
        self.assertFalse(self.jobs)
        self.services.assert_not_called()

    def test_preference_accepts_only_boolean_values(self):
        for value in (1, "true", [], None):
            with self.assertRaises(ValueError):
                self.db.set_prefs(studio_nvidia_default=value)
        self.assertFalse(self.db.get_prefs()["studio_nvidia_default"])
