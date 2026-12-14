"""Persistent personal Dot control, without windows, the network or a real provider."""
import json
import os
from pathlib import Path
import tempfile
import time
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

    def prepare_readme(self):
        (self.repo / "README.md").write_bytes(b"# Proyectos\n\nProyecto de ejemplo.\n")
        api = self.repo / "api.py"
        api.write_bytes(api.read_bytes().replace(b"\r\n", b"\n"))
        git(self.repo, "config", "core.autocrlf", "false")
        git(self.repo, "add", "--renormalize", ".")
        git(self.repo, "commit", "-qm", "readme fixture")
        self.backend.db.set_prefs(auto_work=True, delegated=True)
        self.poll()

    def reply_work(self, text):
        job = self.room.d["job"]
        run = job["run"]
        spool(self.room, run, "response").write_text(json.dumps(
            dict(run=run, request="stub-" + run, text=json.dumps(text))), encoding="utf8")
        self.backend.sv.tick(self.room)

    def test_explicit_channel_task_continues_through_review_and_checked_close(self):
        self.prepare_readme()
        dot_link.run("encargar", "#README.md Sustituye el ejemplo por Dot Chat y Estandarte.")
        self.poll()
        self.assertTrue(self.room.d["work"]["auto"])
        self.assertEqual(self.room.d["work"]["origin"], self.room.last_human())
        for _ in range(4):
            self.backend.sv.tick(self.room)
            if self.room.d["job"]:
                break
        job = self.room.d["job"]
        self.assertEqual(job["phase"], "execute")
        self.assertIn("Dot Chat", json.loads(job["prompt"])["objective"])
        self.assertFalse(job.get("single_reply"))
        self.reply_work(dict(text="Propongo actualizar los proyectos.",
                             content="# Proyectos\n\nDot Chat y Estandarte.\n"))
        for _ in range(4):
            self.backend.sv.tick(self.room)
            if (self.room.d["job"] or {}).get("phase") == "verify":
                break
        review = self.room.d["job"]
        self.assertNotEqual(review["mid"], job["mid"])
        self.reply_work(dict(text="Cumple los criterios.", decision="approve", sha=review["sha"]))
        for _ in range(4):
            self.backend.sv.tick(self.room)
            if not self.room.d["work"]:
                break
        self.poll()
        self.assertIsNone(self.room.d["work"])
        flow = dot_link.run("estado")["flujo"]
        self.assertEqual(flow["estado"], "integrada")
        self.assertEqual(flow["cambio"], review["sha"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), review["sha"])
        self.assertEqual(self.room.d["count"], 2)

    def test_headless_task_preserves_terminal_status_without_opening_a_window(self):
        from unittest.mock import Mock
        self.prepare_readme()
        for mid in self.room.d["members"]:
            self.backend.db.update_member(mid, provider="ollama")
        self.backend.shutdown()
        calls = []

        def respond(job, output, *args):
            calls.append(job["phase"])
            # A concurrent command is rejected without replacing the current job.
            with self.assertRaises(ValueError):
                dot_link.run("encargar", "#README.md Cambia otra cosa.")
            body = (dict(text="Propongo actualizar proyectos.", content="# Proyectos\n\nDot Chat y Estandarte.\n")
                    if job["phase"] == "execute" else
                    dict(text="Cumple los criterios.", decision="approve", sha=job["sha"]))
            output.write_text(json.dumps(dict(text=json.dumps(body), tokens=8)), encoding="utf8")
            return Mock(pid=1234, poll=lambda: 0)

        with patch("dotchat.runtime.launch", side_effect=respond), patch("dotchat.webapp.serve_desktop") as desktop:
            result = dot_link.run("encargar", "#README.md Sustituye el ejemplo por Dot Chat y Estandarte.")
            desktop.assert_not_called()
        self.assertEqual(calls, ["execute", "verify"])
        self.assertEqual(result["flujo"]["estado"], "integrada", result)
        status = dot_link.run("estado")
        self.assertFalse(status["conectado"])
        self.assertEqual(status["flujo"], result["flujo"])
        # A later edit invalidates the saved result, even if it happens in the same second.
        self.restart()
        self.room.human("Nueva petición")
        self.backend.shutdown()
        self.assertNotIn("flujo", dot_link.run("estado"))

    def test_recent_heartbeat_tolerates_clock_resolution_but_not_stale_or_future_dates(self):
        updated = (self.path / "estado.json").stat().st_mtime
        with patch.object(dot_link, "time") as clock:
            for age, online in ((-1, False), (-0.015, True), (0, True), (59, True), (60, False)):
                with self.subTest(age=age):
                    clock.time.return_value = updated + age
                    self.assertEqual(dot_link.run("estado")["conectado"], online)

    def test_stale_heartbeat_never_bypasses_the_live_session_lock(self):
        self.prepare_readme()
        dot_link.run("preguntar", "@Vega Comprueba los riesgos.")
        self.poll()
        run = self.room.d["job"]["run"]
        old = time.time() - 120
        os.utime(self.path / "estado.json", (old, old))
        with self.assertRaisesRegex(ValueError, "sesi"):
            dot_link.run("encargar", "#README.md Cambia el ejemplo.")
        self.assertEqual(self.room.d["job"]["run"], run)
        self.assertEqual(self.room.d["job"]["state"], "calling")
        self.assertFalse(self.room.d["blocked"])

    def test_revocation_stops_headless_work_before_the_next_provider_call(self):
        from unittest.mock import Mock
        self.prepare_readme()
        for mid in self.room.d["members"]:
            self.backend.db.update_member(mid, provider="ollama")
        self.backend.shutdown()
        base = git(self.repo, "rev-parse", "HEAD")

        def revoke(job, output, *args):
            self.assertEqual(job["phase"], "execute")
            dot_link.revoke(self.rid)
            return Mock(pid=1234, poll=lambda: 0)

        with patch("dotchat.runtime.launch", side_effect=revoke) as launch:
            with self.assertRaises(ValueError):
                dot_link.run("encargar", "#README.md Sustituye el ejemplo por Dot Chat y Estandarte.")
            launch.assert_called_once()
        self.assertFalse(self.path.exists())
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), base)
        self.restart()
        self.assertTrue(self.room.d["blocked"])
        self.assertFalse(self.room.d["work"]["auto"])
        self.assertNotEqual(self.room.d["job"]["state"], "calling")

    def test_chat_orders_validate_mentions_and_do_not_interrupt_active_work(self):
        self.prepare_readme()
        self.backend.sv.send(self.room, "@Desconocido actualiza #README.md para describir Dot Chat")
        self.assertIsNone(self.room.d["work"])
        self.assertEqual(self.room.d["count"], 0)
        self.backend.sv.send(self.room, "Actualiza #README.md para describir Dot Chat y Estandarte")
        self.assertTrue(self.room.d["work"]["auto"])
        message = self.room.last_human()
        with self.assertRaises(ValueError):
            self.backend.sv.send(self.room, "Actualiza #README.md para otra cosa")
        self.assertEqual(self.room.last_human(), message)
        self.assertTrue(self.room.d["work"]["auto"])
