"""Verify that linked and idle legacy rooms use the configured workflow."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dotchat.gitops import git
from dotchat.store import StoreDB


class DefaultEngineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = StoreDB(self.root / "private")
        self.addCleanup(self.db.close)
        env = patch.dict(os.environ, {"HERMES_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)

    def repo(self, name):
        path = self.root / name
        path.mkdir()
        git(path, "init", "-q", "--initial-branch=main")
        (path / "app.py").write_text("print('hola')\n", encoding="utf-8")
        git(path, "add", "app.py")
        git(path, "-c", "user.name=Demo", "-c", "user.email=demo@localhost", "commit", "-qm", "Base")
        return path

    def test_links_use_paperclip_only_when_it_is_configured(self):
        legacy = self.db.register_or_adopt(self.repo("legacy"), attach_starter_team=False)
        self.assertEqual(legacy.engine(), "dotkit")
        self.db.set_api_key("paperclip", custom_url="http://127.0.0.1:9311")
        self.db.set_api_key("hermes", custom_url="http://127.0.0.1:9312")
        new = self.db.register_or_adopt(self.repo("new"), attach_starter_team=False)
        self.assertEqual(new.engine(), "paperclip")
        self.assertEqual(new.d["paperclip"]["base_url"], "http://127.0.0.1:9311")
        self.assertEqual(new.d["paperclip"]["hermes_url"], "http://127.0.0.1:9312")
        self.db.clear_api_key("hermes")
        from_room = self.db.register_or_adopt(self.repo("from-room"), attach_starter_team=False)
        self.assertEqual(from_room.engine(), "paperclip")
        self.assertIs(self.db.register_or_adopt(legacy.root, attach_starter_team=False), legacy)
        self.assertEqual(legacy.engine(), "dotkit")

    def test_migration_preserves_history_and_defers_busy_or_manual_choices(self):
        room = self.db.register_or_adopt(self.repo("legacy"), attach_starter_team=False)
        message = room.human("Mensaje anterior")
        self.db.set_api_key("hermes", custom_url="http://127.0.0.1:9312")
        room.d["queue"] = [dict(mid="test", message=message)]
        self.assertFalse(room.adopt_preferred_engine())
        room.d["queue"] = []
        room.d["draft"] = {"path": "app.py"}
        self.assertFalse(room.adopt_preferred_engine())
        room.d["draft"] = None
        with patch.object(room, "status", side_effect=ValueError("Git inaccesible")):
            self.assertFalse(room.adopt_preferred_engine())
        self.assertTrue(room.adopt_preferred_engine())
        self.assertFalse(room.adopt_preferred_engine())
        self.assertEqual(room.engine(), "paperclip")
        self.assertEqual(room.d["paperclip"]["hermes_url"], "http://127.0.0.1:9312")
        self.assertEqual([e["id"] for e in room.events() if e.get("human")], [message])

        # Older versions recorded deliberate switches in events only.
        room.set_engine("dotkit")
        self.assertFalse(room.adopt_preferred_engine())
        manual = self.db.create_chat_for_project(room.root, engine="dotkit", attach_starter_team=False)
        manual.set_engine("dotkit", explicit=True)
        self.assertFalse(manual.adopt_preferred_engine())

    def test_first_chat_keeps_the_requested_engine_on_new_repository(self):
        chat = self.db.create_chat_for_project(self.repo("room"), attach_starter_team=False, engine="paperclip")
        self.assertEqual(chat.engine(), "paperclip")


if __name__ == "__main__":
    unittest.main()
