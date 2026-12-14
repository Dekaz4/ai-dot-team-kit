"""Reproduce the first Studio setup without a provider, binary, or real credential."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dotchat import opencode_settings as settings, paperclip_engine as engine, studio_projects
from dotchat.store import Room, StoreDB


class StudioDefaults(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = StoreDB(self.root / "private")
        self.addCleanup(lambda: self.store.close())

    def room(self, name):
        data = dict(id=name, root=name, common=name, engine="paperclip", studio_project={"kind": "scaffold"},
                    blocked=False, pending=None, job=None, work=None)
        room = Room(self.store, data)
        self.store.rooms[name] = room
        room.save()
        return room

    def test_create_copies_portable_choices_only_and_binds_a_fresh_local_grant(self):
        source = self.room("origin")
        source.d["paperclip"].update(llm_provider="nvidia", hermes_url="http://127.0.0.1:8650",
                                     history=[{"session": "private-history"}])
        settings.configure(source, dict(enabled=True, use_hermes=True, model="qwen/code", timeout_seconds=830,
                                        agent_models={"personal": "vendor/agent"},
                                        consent=dict(approved=True, data_scope=dict(code=True, messages=True, memory=True))))
        source.d["opencode"].update(binary_path="private-path", api_key="private-value")
        before = deepcopy(source.d)
        room = studio_projects.create_project(self.store, "Aplicación para ganar dinero", request_id="first",
                                              project_root=self.root / "new", source_room=source)
        self.assertEqual(source.d, before)
        self.assertEqual(engine.room_llm_provider(room), "nvidia")
        self.assertEqual(room.d["paperclip"]["hermes_url"], "http://127.0.0.1:8642")
        self.assertEqual(room.d["paperclip"]["history"], [])
        self.assertEqual(room.d["opencode"], dict(enabled=True, use_hermes=True, model="qwen/code",
                                                   timeout_seconds=830, binary_path="", agent_models={}))
        self.assertNotIn("external_provider_consents", room.d)
        self.assertFalse(settings.session_scope(room))
        with self.assertRaisesRegex(ValueError, "Autoriza NVIDIA"):
            settings.execution_settings(room, "personal")
        with self.assertRaisesRegex(engine.HermesError, "autoriza"):
            engine.make_clients(room)
        with self.assertRaisesRegex(ValueError, "código"):
            settings.configure(room, {"consent": dict(approved=True, data_scope=dict(messages=True))})
        settings.configure(room, {"consent": dict(approved=True, data_scope=dict(code=True))})
        with patch.object(settings, "nvidia_key", return_value="synthetic-key"):
            options = settings.execution_settings(room, "personal")
        self.assertEqual(options["data_scope"], dict(code=True, messages=False, memory=False))
        self.assertNotEqual(options["session_scope"], settings.session_scope(source))
        self.assertEqual(options["model"], "qwen/code")
        self.assertEqual(source.d, before)

    def test_fresh_or_repaired_scaffold_stays_unapproved_after_restart(self):
        self.store.set_prefs(default_provider="nvidia")
        room = self.room("legacy")
        self.assertTrue(settings.apply_studio_defaults(room))
        self.store.close()
        self.store = StoreDB(self.root / "private")
        room = self.store.rooms["legacy"]
        self.assertTrue(engine._combined(room))
        self.assertEqual(engine.room_llm_provider(room), "nvidia")
        self.assertEqual(settings.public_settings(room)["model"], settings.DEFAULT_MODEL)
        self.assertEqual(settings.session_scope(room), "")
        self.assertFalse(settings.apply_studio_defaults(room))
        settings.configure(room, dict(enabled=False, model="vendor/explicit"))
        self.assertFalse(settings.apply_studio_defaults(room))
        self.assertEqual(settings.public_settings(room)["model"], "vendor/explicit")
        self.assertFalse(settings.is_enabled(room))

    def test_target_provider_wins_and_unknown_or_unsafe_defaults_do_not_transfer(self):
        source = self.room("source")
        source.d["paperclip"]["llm_provider"] = "nvidia"
        source.d["opencode"] = dict(enabled=False, use_hermes=False, model="../path", timeout_seconds=50000)
        room = self.room("target")
        room.d["paperclip"]["llm_provider"] = "openai"
        self.assertTrue(settings.apply_studio_defaults(room, source))
        self.assertEqual(engine.room_llm_provider(room), "openai")
        self.assertFalse(settings.is_enabled(room))
        self.assertEqual(room.d["opencode"]["model"], settings.DEFAULT_MODEL)
        self.assertEqual(room.d["opencode"]["timeout_seconds"], 600)
        self.store.set_prefs(default_provider="openrouter")
        room = self.room("openrouter")
        self.assertFalse(settings.apply_studio_defaults(room))
        self.assertEqual(engine.room_llm_provider(room), "openrouter")

    def test_existing_gateway_and_repository_owners_are_never_displaced(self):
        other = self.room("owner")
        other.d["paperclip"].update(llm_provider="nvidia", hermes_url="http://localhost:8642/")
        settings.configure(other, dict(enabled=True, use_hermes=True))
        before = deepcopy(other.d)
        room = self.room("alias")
        self.assertFalse(settings.apply_studio_defaults(room))
        self.assertNotIn("opencode", room.d)
        with self.assertRaisesRegex(ValueError, "otro proveedor"):
            settings.configure(room, dict(enabled=True, use_hermes=True))
        room.d["paperclip"]["llm_provider"] = "nvidia"
        room.d["common"] = other.d["common"]
        self.assertFalse(settings.apply_studio_defaults(room))
        self.assertEqual(other.d, before)

    def test_no_repair_of_non_studio_rooms_templates_or_work_in_progress(self):
        room = self.room("busy")
        for field in ("active_task", "chat_run", "specialist_run", "pending_review", "history"):
            with self.subTest(field=field), patch.dict(room.d["paperclip"], {field: ["reserved"]}):
                self.assertFalse(settings.apply_studio_defaults(room))
        for overrides in (dict(studio_project=None), dict(studio_project={"kind": "invoice"}),
                          dict(engine="dotkit"), dict(blocked=True),
                          dict(external_provider_consents={"nvidia_build": {"approved": False}})):
            with self.subTest(fields=overrides), patch.dict(room.d, overrides):
                self.assertFalse(settings.apply_studio_defaults(room))
        self.assertNotIn("opencode", room.d)
