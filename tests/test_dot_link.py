"""Persistent personal Dot control, without windows, the network or a real provider."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from demo import fixture, git
from dotchat import dot_link
from dotchat.runtime import spool
from dotchat.store import StoreDB
from dotchat.webapp import ChatBackend
from dotkit.cli import dispatch


class DotLink(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.home, self.repo = root / "data", root / "project"
        self.repo.mkdir()
        req = fixture(self.repo)
        req.pop("task")
        dispatch(self.repo, "adopt", req)
        links = patch.object(dot_link, "LINKS", root / "channels")
        links.start()
        self.addCleanup(links.stop)
        db = StoreDB(self.home)
        self.backend = ChatBackend(db)
        self.addCleanup(lambda: self.backend.shutdown())
        self.room = db.register(self.repo)
        self.rid = self.room.id
        for name, profile in (("Vega", "backend"), ("Lúa", "review")):
            self.room.attach(db.member(name, profile, "bridge", instructions="perfil reservado"))
        self.backend.dot_request("enable", self.rid)
        self.assertTrue(self.backend.dot_request("persist", self.rid)["persistent"])
        self.path = dot_link.folder(self.rid)

    def restart(self):
        self.backend.shutdown()
        self.backend = ChatBackend(StoreDB(self.home))
        self.room = self.backend.db.rooms[self.rid]

    def poll(self):
        channel = self.backend.dot_channels[self.rid]
        channel.next_check = 0
        return channel.poll(self.backend.sv)

    def test_works_with_window_closed_and_delivers_one_note_after_restart(self):
        self.backend.shutdown()
        state = dot_link.run("estado")
        self.assertFalse(state["conectado"])
        self.assertEqual(len(state["equipo"]), 2)
        self.assertNotIn("perfil reservado", str(state))
        review = dot_link.run("revisar", "api.py")
        self.assertEqual(review["revision"], git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(review["archivos"], 1)
        self.assertEqual(dot_link.run("mensaje", "Revisa los casos límite.")["llamadas_api"], 0)
        with self.assertRaises(FileExistsError):
            dot_link.run("mensaje", "Duplicado")
        with self.assertRaises(ValueError):
            dot_link.run("preguntar", "@Vega, ¿qué riesgos ves?")
        self.restart()
        self.assertTrue(self.poll())
        self.assertTrue(dot_link.run("estado")["conectado"])
        self.assertFalse(self.poll())
        self.restart()
        self.assertFalse(self.poll())
        self.assertEqual([e["text"] for e in self.room.events() if e.get("personal_dot")],
                         ["Revisa los casos límite."])
        self.assertIsNone(self.room.d["job"])
        self.assertEqual(self.room.d["count"], 0)

    def test_single_agent_never_fans_out_even_if_it_mentions_the_whole_team(self):
        dot_link.run("preguntar", "@equipo revisad el repo")
        self.poll()
        self.assertIsNone(self.room.d["job"])
        dot_link.run("preguntar", "@Vega ¿qué riesgos ves?")
        with self.assertRaises(FileExistsError):
            dot_link.run("preguntar", "@Lúa otra pregunta")
        self.poll()
        job = self.room.d["job"]
        self.assertTrue(job["single_reply"])
        self.assertNotIn("consult", job)
        run = job["run"]
        spool(self.room, run, "response").write_text(json.dumps(
            dict(run=run, request="stub-" + run, text="@equipo, contrastadlo con @Lúa.")), encoding="utf8")
        self.backend.sv.tick(self.room)
        self.assertEqual(self.room.d["count"], 1)
        self.assertIsNone(self.room.d["job"])
        self.assertFalse(self.room.d["queue"])

    def test_headless_question_launches_one_specialist_and_no_server(self):
        self.backend.db.update_member(self.room.d["members"][0], provider="ollama")
        self.backend.shutdown()

        def respond(job, output, *args):
            from unittest.mock import Mock
            self.assertTrue(job.get("single_reply"))
            self.assertFalse((self.path / "estado.json").exists())
            output.write_text(json.dumps({"text": "@equipo, revisaría las esperas.", "tokens": 8}), encoding="utf8")
            return Mock(pid=1234, poll=lambda: 0)

        with patch("dotchat.runtime.launch", side_effect=respond) as launch, \
             patch("dotchat.webapp.serve_desktop") as desktop:
            answer = dot_link.run("preguntar", "@Vega ¿qué revisarías?")
            self.assertEqual(answer["autor"], "Vega")
            launch.assert_called_once()
            desktop.assert_not_called()
        self.restart()
        self.assertEqual(self.room.d["count"], 1)
        self.assertFalse(self.room.d["queue"])
        self.assertIsNone(self.room.d["job"])

    def test_paid_actions_expire_and_disconnect_revokes_offline_access(self):
        dot_link.run("debate", "@equipo valorad esta idea")
        self.restart()
        self.assertFalse(self.poll())
        self.assertIsNone(self.room.d["job"])
        self.backend.dot_request("disable", self.rid)
        self.assertFalse(self.path.exists())
        with self.assertRaises(ValueError):
            dot_link.run("revisar", "api.py", self.rid)
        self.restart()
        self.assertFalse(self.backend.dot_channels)
