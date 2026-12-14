"""Reproduce the MASTER, MiDot and delivery paths without sending a project to a provider."""
from contextlib import closing
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from dotchat import backup, dot_link, opencode_settings, studio_projects, webapp
from dotchat.gitops import git
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import _init_git_repo


class StudioEntry(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home = root / "data"
        self.enterContext(patch.object(dot_link, "LINKS", root / "channels"))
        self.enterContext(patch.dict(os.environ, {"DOTCHAT_PROJECTS_DIR": str(root / "products")}))
        self.enterContext(patch.object(webapp.ChatBackend, "_maybe_autostart_services"))
        self.db = StoreDB(self.home)
        self.addCleanup(self.db.close)
        self.addCleanup(studio_projects.stop_all)
        self.backend = webapp.ChatBackend(self.db, auto_shutdown=False)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), webapp.make_handler(self.backend, None))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, endpoint, **params):
        req = Request(f"http://127.0.0.1:{self.server.server_port}/api/{endpoint}",
                      data=json.dumps(params).encode(), headers={"X-DotChat-Token": self.backend.token,
                                                                 "Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=100) as response:
                return json.load(response)
        except HTTPError as exc:
            raise AssertionError(exc.read().decode()) from exc

    def source(self):
        repo = self.home.parent / "origin"
        self.sha = _init_git_repo(repo)
        return self.db.register_or_adopt(repo, engine="paperclip")

    def test_from_master_to_invoice_then_restart_without_writing_source_or_paying(self):
        room = self.source()
        state = git(room.root, "rev-parse", "team-state")
        with patch.object(self.backend, "_services_ready", side_effect=AssertionError("unexpected dispatch")) as services:
            ask = self.post("send", room_id=room.id, request_id="draft", text="Quiero crear una aplicación")
            self.assertEqual(ask["studio"]["action"], "clarify_project")
            order = dict(room_id=room.id, request_id="invoice", text="Para guardar facturas con varios conceptos")
            created = self.post("send", **order)["studio"]
            self.assertEqual(created, self.post("send", **order)["studio"])
            self.assertEqual(len(self.db.rooms), 2)
            self.assertEqual(created["project"]["status"], "verified")
            product = self.db.rooms[created["room_id"]]
            self.assertFalse(opencode_settings.public_settings(product)["consent"]["approved"])
            self.assertEqual(git(room.root, "rev-parse", "HEAD"), self.sha)
            self.assertEqual(git(room.root, "rev-parse", "team-state"), state)
            self.assertFalse(git(room.root, "status", "--porcelain"))
            for _ in range(2):
                result = self.post("send", room_id=product.id, request_id="status", text="¿Y ahora?")
            self.assertEqual(result["room"]["studio_project"]["kind"], "invoice")
            self.assertFalse(result["room"]["studio_state"]["active"])
            self.assertEqual(sum((e.get("evidence") or {}).get("kind") == "task_status" for e in product.events()), 1)
            services.assert_not_called()
        url = self.post("studio/open", room_id=product.id)["url"]
        data = urlencode(dict(client="Ana & Sol", description=["Bolsa", "Caja"], units=[2, 1],
                              price=["11,97", "0.05"]), doseq=True).encode()
        with urlopen(url + "guardar", data, timeout=10) as response:
            self.assertIn("23,99", response.read().decode())
        self.post("studio/close", room_id=product.id)
        again = self.post("studio/open", room_id=product.id)["url"]
        self.assertNotEqual(url, again)
        with urlopen(again + "1", timeout=10) as response:
            page = response.read().decode()
            for fragment in ("Ana &amp; Sol", "Bolsa", "Caja", "23,99"):
                self.assertIn(fragment, page)
        (Path(product.root) / "app.py").write_text("print(1)", encoding="utf-8")
        self.assertEqual(self.backend.serialize_room(product)["studio_project"]["status"], "pending")
        with self.assertRaises(AssertionError):
            self.post("studio/open", room_id=product.id)

    def test_no_room_then_local_controls_and_separate_dekaz_order(self):
        result = self.post("studio/create", text="Crea una herramienta de consola para contar archivos",
                           request_id="standalone", restart=True)
        room = self.db.rooms[result["room_id"]]
        self.assertEqual(result["project"]["kind"], "cli")
        self.assertTrue(self.post("send", room_id=room.id, text="Pausa")["room"]["blocked"])
        self.assertFalse(self.post("send", room_id=room.id, text="Reanuda")["room"]["blocked"])
        self.post("send", room_id=room.id, text="Quiero crear una aplicación")
        self.post("stop", room_id=room.id, action="cancel")
        self.assertNotIn("studio_draft", room.d)
        link = dot_link.enable(self.home, room.id, room.root, "main")
        self.db.close()
        for _ in range(2):
            receipt = dot_link.run("encargar", "Crea una app para gestionar facturas", room_id=room.id,
                                   request_id="same-message")
            self.assertEqual(receipt["studio"]["project"]["kind"], "invoice")
        with closing(StoreDB(self.home)) as reopened:
            self.assertEqual(len(reopened.rooms), 2)
            self.assertEqual(sum(e.get("origin_channel") == "dekaz" for e in reopened.rooms[room.id].events()), 1)
            self.assertTrue(link)

    def test_migration_backed_up_before_first_change_and_replay_safe(self):
        room = self.source()
        with self.db.db:
            self.db.db.execute("DELETE FROM settings WHERE key='studio_migration_v1'")
        self.db.close()
        for _ in range(2):
            with closing(StoreDB(self.home)) as other:
                self.assertIn(room.id, other.rooms)
        archives = list((self.home / "backups").glob("pre-studio-*.zip"))
        self.assertEqual(len(archives), 1)
        dest = self.home.parent / "restored"
        backup.restore_backup(archives[0], dest)
        with closing(StoreDB(dest)) as restored:
            self.assertEqual(restored.rooms[room.id].root, room.root)
            self.assertEqual(restored.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_legacy_release_control_and_duplicate_commands(self):
        room = self.source()
        pc = room.d["paperclip"]
        pc["auto_chain"] = {"finishing": True, "release_stage": "final_polish", "active": True}
        room.save()
        with patch.object(self.backend, "_drive_paperclip_chat_async") as drive:
            status = self.post("send", room_id=room.id, request_id="q", text="¿Y ahora?")
            self.assertEqual(status["room"]["studio_state"]["state"], "incomplete")
            drive.assert_not_called()
            for _ in range(2):
                self.post("send", room_id=room.id, request_id="resume", text="Pues reanúdalo")
            drive.assert_called_once()
            self.assertEqual(pc["auto_chain"]["release"]["revision"], self.sha)
            self.post("send", room_id=room.id, request_id="cancel", text="Cancela el cierre")
            self.assertFalse(pc["auto_chain"]["finishing"])
            self.post("send", room_id=room.id, request_id="resume", text="Pues reanúdalo")
            drive.assert_called_once()
            self.assertFalse(pc["auto_chain"]["finishing"])
