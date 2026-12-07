"""Real file exchange, Git state and provider bridge, with no external account."""
import json
from pathlib import Path
import tempfile
import unittest

from demo import fixture, git
from dotchat.runtime import spool
from dotchat.store import StoreDB
from dotchat.webapp import ChatBackend
from dotkit.cli import dispatch


class PersonalDot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.repo = root / "project"
        self.repo.mkdir()
        request = fixture(self.repo)
        request.pop("task")
        dispatch(self.repo, "adopt", request)
        self.db = StoreDB(root / "data")
        self.backend = ChatBackend(self.db)
        self.addCleanup(self.backend.shutdown)
        self.room = self.db.register(self.repo)
        for name, role in [("Vega", "backend"), ("Lua", "review")]:
            self.room.attach(self.db.member(name, role, "bridge", instructions="Especialidad privada"))
        self.room.human("token=solo-un-ejemplo")
        self.message = self.room.last_human()
        self.assertFalse(self.backend.dot_request("status", self.room.id)["enabled"])
        self.info = self.backend.dot_request("enable", self.room.id)
        self.channel = self.backend.dot_channels[self.room.id]
        self.file = self.channel.folder / "estado.json"

    def state(self):
        return json.loads(self.file.read_text("utf8"))

    def poll(self):
        self.channel.next_check = 0
        return self.channel.poll(self.backend.sv)

    def send(self, action, text="", turn=None):
        data = dict(turno=turn or self.state()["turno"], accion=action, texto=text)
        self.channel.inbox.write_text(json.dumps(data), encoding="utf8")
        self.assertTrue(self.poll())
        self.assertFalse(self.channel.inbox.exists())

    def test_note_is_separate_from_user_and_channel_can_be_revoked(self):
        self.assertIn(str(self.channel.folder), self.info["prompt"])
        self.assertTrue(self.backend.serialize_room(self.room)["personal_dot_enabled"])
        exported = self.file.read_text("utf8")
        for value in ("solo-un-ejemplo", self.backend.token, "Especialidad privada", self.repo.name + "/api.py"):
            self.assertNotIn(value, exported)
        self.assertEqual(self.state()["revision"], git(self.repo, "rev-parse", "HEAD"))
        self.assertFalse(self.poll())
        turn = self.state()["turno"]
        self.send("mensaje", "Primero revisaría la documentación.")
        event = self.room.events(1)[0]
        self.assertTrue(event["personal_dot"])
        self.assertFalse(event.get("human"))
        self.assertEqual(self.room.last_human(), self.message)
        self.send("mensaje", "Duplicado", turn)
        self.assertEqual(self.room.events(1)[0], event)
        self.assertFalse(self.backend.dot_request("disable", self.room.id)["enabled"])
        self.assertFalse(self.backend.serialize_room(self.room)["personal_dot_enabled"])
        self.assertFalse(self.channel.folder.exists())
        self.assertNotIn(self.room.id, self.backend.dot_channels)

    def test_progress_snapshot_filters_sensitive_failure_details(self):
        message = self.room.human("Actualiza el README")
        self.room.event("Sistema", "password=private-example", notice=True,
                        blocked_task=True, failed_for=message)
        self.poll()
        exported = self.file.read_text("utf8")
        self.assertNotIn("private-example", exported)
        self.assertEqual(self.state()["flujo"]["bloqueo"], "[contenido omitido]")
        self.db.set_prefs(auto_work=True, delegated=True)
        self.backend.sv.send(self.room, "Actualiza #api.py para token=private-example")
        self.poll()
        self.assertNotIn("private-example", self.file.read_text("utf8"))
        self.assertEqual(self.state()["tarea"]["title"], "[contenido omitido]")

    def test_debate_reaches_real_room_members_without_attaching_files(self):
        self.send("debate", "@equipo comentad #api.py y proponed pruebas")
        job = self.room.d["job"]
        self.assertFalse(job.get("consult"))
        self.assertEqual(len(self.room.d["queue"]), 1)
        packet = json.loads(spool(self.room, job["run"], "request").read_text("utf8"))
        prompt = json.loads(packet["prompt"])
        self.assertEqual(prompt["conversation"][-1]["author"], "Mi Dot")
        self.assertNotIn("attachments", prompt)
        self.assertEqual(self.state()["acciones"], ["mensaje"])
        self.send("buscar")
        self.assertEqual(job["run"], self.room.d["job"]["run"])

    def test_read_only_consultation_and_delegated_search_are_distinct(self):
        self.db.set_prefs(auto_work=True, delegated=True)
        self.poll()
        self.assertIn("buscar", self.state()["acciones"])
        self.send("revisar")
        for i in range(3):
            job = self.room.d["job"]
            self.assertFalse(job["consult"]["execute"])
            run = job["run"]
            spool(self.room, run, "response").write_text(json.dumps(
                dict(run=run, request="stub-" + run, text="Revisaría los casos límite.")), encoding="utf8")
            self.backend.sv.tick(self.room)
        self.assertIsNone(self.room.d["work"])
        self.poll()
        self.assertTrue(self.state()["opciones"])
        self.send("buscar")
        turn = self.room.d["job"]["consult"]
        self.assertTrue(turn["delegated_search"] and turn["execute"])
        self.assertEqual(turn["message"], self.room.last_human())

    def test_stale_revision_disabled_actions_and_invalid_inputs_are_rejected(self):
        old_turn = self.state()["turno"]
        (self.repo / "api.py").write_text("print('nuevo')\n", encoding="utf8")
        git(self.repo, "commit", "-qam", "other work")
        self.send("mensaje", "Versión obsoleta", old_turn)
        for action, text in [("integrar", ""), ("publicar", ""), ("buscar", ""),
                             ("debate", "@otra hola"), ("revisar", "haz un push"),
                             ("mensaje", "password=ficticio")]:
            self.send(action, text)
        self.channel.inbox.write_bytes(b"x" * 9000)
        self.assertTrue(self.poll())
        self.room.d["blocked"] = True
        self.send("mensaje", "No debe pasar en pausa")
        self.assertEqual(self.state()["acciones"], [])
        self.assertFalse(any(e.get("personal_dot") for e in self.room.events()))
        self.assertIsNone(self.room.d["job"])
