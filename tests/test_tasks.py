"""Explicit requests travel through real Git turns, review and checked closure."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from demo import fixture, git
from dotchat import automation, evidence, impact, tasks
from dotchat.runtime import Supervisor, spool
from dotchat.store import StoreDB
from dotkit.cli import dispatch


class DirectedTasks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        request = fixture(self.repo)
        git(self.repo, "config", "core.autocrlf", "false")
        # Match the committed blobs regardless of the host's global autocrlf setting.
        # The production Git wrapper deliberately ignores global configuration.
        for name in ("api.py", "README.md"):
            path = self.repo / name
            path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
        git(self.repo, "add", "--renormalize", ".")
        request.pop("task")
        dispatch(self.repo, "adopt", request)
        self.db = StoreDB(root / "private")
        self.addCleanup(self.db.close)
        self.room = self.db.register(self.repo)
        self.writer = self.db.member("Nico", "backend", "bridge", model="fake")
        self.reviewer = self.db.member("Brais", "review", "bridge", model="fake")
        self.room.attach(self.writer)
        self.room.attach(self.reviewer)
        self.db.set_prefs(auto_work=True, delegated=True)
        self.sv = Supervisor()
        self.base = git(self.repo, "rev-parse", "HEAD")

    def begin(self, text="Actualiza #README.md para dejar solo Dot Chat y Estandarte como proyectos reales"):
        message = self.room.human(text)
        draft = tasks.prepare(self.room, message, text)
        self.assertEqual(draft["sha"], self.base)
        self.assertEqual(draft["lead"], self.writer)
        self.assertEqual(draft["reviewer"], self.reviewer)
        automation.start(self.room)
        return self.until("execute")

    def until(self, phase):
        for _ in range(10):
            job = self.room.d["job"] or {}
            if job.get("state") == "calling" and job.get("phase") == phase:
                return job
            self.sv.tick(self.room)
        self.fail(str(tasks.status(self.room)))

    def answer(self, data=None, **meta):
        job = self.room.d["job"]
        packet = dict(run=job["run"], request="test-" + job["run"], **meta)
        if data is not None:
            packet["text"] = json.dumps(data)
        spool(self.room, job["run"], "response").write_text(json.dumps(packet), encoding="utf8")
        self.sv.tick(self.room)

    def finish_document(self, content):
        self.answer(dict(text="Entrega para revisión", content=content))
        review = self.until("verify")
        self.answer(dict(text="Criterios comprobados", decision="approve", sha=review["sha"]))
        for _ in range(8):
            if not self.room.d["work"]:
                break
            self.sv.tick(self.room)
        return review["sha"]

    def test_request_rejection_correction_same_reviewer_and_checked_integration(self):
        job = self.begin()
        self.assertEqual(job["mid"], self.writer)
        self.assertEqual(tasks.status(self.room)["estado"], "ejecución")
        first = "# Proyectos\n\n- Dot Chat: chat de agentes.\n- Estandarte: juego.\n"
        self.answer(dict(text="Entrega inicial", content=first))
        review = self.until("verify")
        self.assertEqual(review["mid"], self.reviewer)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)
        self.assertEqual(tasks.status(self.room)["estado"], "revisión")
        first_sha = review["sha"]
        self.answer(dict(text="Describe Estandarte como estrategia medieval en tiempo real", decision="reject", sha=first_sha))
        corrected = self.until("execute")
        self.assertEqual(corrected["mid"], self.writer)
        second = first.replace("Estandarte: juego.", "Estandarte: estrategia medieval en tiempo real.")
        self.answer(dict(text="Descripción corregida", content=second))
        final_review = self.until("verify")
        self.assertEqual(final_review["mid"], self.reviewer)
        self.assertNotEqual(first_sha, final_review["sha"])
        self.answer(dict(text="Alcance y descripción comprobados", decision="approve", sha=final_review["sha"]))
        for _ in range(8):
            if not self.room.d["work"]:
                break
            self.sv.tick(self.room)
        self.assertIsNone(self.room.d["work"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), final_review["sha"])
        self.assertEqual(self.room.status()["last_closure"]["approved"], final_review["sha"])
        self.assertEqual((self.repo / "README.md").read_text(encoding="utf8"), second)
        closed = tasks.status(self.room)
        self.assertEqual(closed["estado"], "integrada")
        self.assertEqual(closed["cambio"], final_review["sha"])
        self.assertTrue(closed["id"].startswith("CHAT-"))
        self.assertIn("Dot Chat y Estandarte", closed["objetivo"])
        count = self.room.d["count"]
        self.assertFalse(self.sv.tick(self.room))
        self.assertEqual(count, 4)
        self.assertEqual(self.room.d["count"], count)

    def test_questions_and_analysis_do_not_grant_work(self):
        for text in ("¿Puedes actualizar #README.md?", "Analiza #README.md y dime cómo lo mejorarías",
                     "Brais propone modificar README.md", "No cambies #README.md", "Actualiza esto"):
            self.assertFalse(tasks.requested(text), text)
        self.sv.send(self.room, "¿Puedes actualizar #README.md?")
        self.assertIsNone(self.room.d["work"])
        self.assertIsNone(self.room.d["job"]["phase"])
        self.assertIsNone(self.room.status()["task"])

    def test_prepare_accepts_unambiguous_readme_and_preserves_pending_task(self):
        text = "Deja en el README solamente Dot Chat y Estandarte"
        self.assertTrue(tasks.requested(text))
        message = self.room.human(text)
        draft = tasks.prepare(self.room, message, text)
        self.assertEqual(draft["report"]["path"], "README.md")
        newer = self.room.human("Actualiza #api.py para validar cantidades")
        with self.assertRaisesRegex(ValueError, "propuesta pendiente"):
            tasks.prepare(self.room, newer, "Actualiza #api.py para validar cantidades")
        self.assertEqual(self.room.d["draft"], draft)

    def test_ambiguous_or_multiple_paths_never_start_a_task(self):
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "README.md").write_text("# Más documentación\n", encoding="utf8")
        git(self.repo, "add", "docs/README.md")
        git(self.repo, "commit", "-qm", "Additional README")
        for text in ("Actualiza el README para describir los proyectos",
                     "Actualiza #README.md y #api.py para corregir errores",
                     "Actualiza #missing.py para corregir el error"):
            message = self.room.human(text)
            with self.assertRaises(ValueError):
                tasks.prepare(self.room, message, text)
            self.assertIsNone(self.room.d.get("draft"))
            self.assertIsNone(self.room.d["work"])

    def test_provider_failure_and_pause_are_visible_without_continuation(self):
        self.begin()
        self.answer(error="Cuota agotada", error_kind="quota")
        self.sv.tick(self.room)
        count = self.room.d["count"]
        info = tasks.status(self.room)
        self.assertEqual(info["estado"], "bloqueada")
        self.assertIn("Cuota", info["bloqueo"])
        self.assertFalse(self.sv.tick(self.room))
        self.assertEqual(self.room.d["count"], count)
        self.room.d["blocked"] = True
        self.room.save()
        self.assertEqual(tasks.status(self.room)["estado"], "bloqueada")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)

    def test_failed_assignment_status_exposes_the_current_blocker(self):
        message = self.room.human("Actualiza #missing.py para corregir el error")
        self.room.event("Dekaz", "No existe el archivo solicitado.", notice=True,
                        blocked_task=True, failed_for=message)
        info = tasks.status(self.room)
        self.assertEqual(info["estado"], "bloqueada")
        self.assertEqual(info["responsable"], "Dekaz")
        self.assertIn("No existe", info["bloqueo"])

    def test_generic_code_request_is_reviewed_but_requires_integration_decision(self):
        self.begin("Actualiza #api.py para rechazar las cantidades negativas")
        content = "def quantity(n):\n    if n < 0:\n        raise ValueError('negative')\n    return n\n"
        sha = self.finish_document(content)
        self.assertIsNotNone(self.room.d["work"])
        self.assertEqual(self.room.d["work"]["presented"], sha)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)
        self.assertEqual(tasks.status(self.room)["estado"], "bloqueada")

    def test_instruction_documents_and_active_links_require_a_decision(self):
        cases = (("AGENTS.md", "# Instrucciones\n", "Texto nuevo\n", True),
                 ("README.md", "# Proyectos\n", "[Dot Chat](https://example.com)\n", False),
                 ("README.md", "# Proyectos\n", "[Acceso](javascript:run())\n", True))
        for path, content, addition, expected in cases:
            with self.subTest(path=path, addition=addition):
                (self.repo / path).write_text(content, encoding="utf8")
                git(self.repo, "add", path)
                git(self.repo, "commit", "-qm", "document base")
                base = git(self.repo, "rev-parse", "HEAD")
                report = dict(rule="requested-change", path=path, sha=base, symbol="")
                (self.repo / path).write_text(content + addition, encoding="utf8")
                git(self.repo, "commit", "-qam", "document candidate")
                head = git(self.repo, "rev-parse", "HEAD")
                task = dict(base=base, head=head, plan=dict(verify="review"),
                            approval=dict(sha=head, decision="approve", actor="member-" + self.reviewer))
                work = dict(path=path, report=report, bindings=dict(review=self.reviewer),
                            proof=dict(ok=True, sha=head, tested=False))
                manual, reason = impact.assess(self.room, task, work)
                self.assertEqual(manual, expected, reason)
                self.assertTrue(reason)

    def test_requested_change_static_check_still_rejects_bad_python(self):
        with self.assertRaises(SyntaxError):
            evidence.validate_change("api.py", "x = 1\n", "def broken(\n", dict(path="api.py", rule="requested-change"))

    def test_idle_deadline_renews_only_after_a_valid_request_and_keeps_accounting(self):
        self.room.d.update(began=10, count=2, reserved=200, tokens=50)
        limits = dict(self.room.d["limits"])
        with patch("dotchat.tasks.time") as clock:
            clock.time.return_value = 100000
            text = "Actualiza #missing.py para corregir el error"
            message = self.room.human(text)
            with self.assertRaises(ValueError):
                tasks.prepare(self.room, message, text)
            self.assertEqual(self.room.d["began"], 10)
            text = "Actualiza #README.md para describir los dos proyectos"
            message = self.room.human(text)
            tasks.prepare(self.room, message, text)
        self.assertEqual(self.room.d["began"], 100000)
        self.assertEqual(self.room.d["count"], 2)
        self.assertEqual(self.room.d["reserved"], 200)
        self.assertEqual(self.room.d["tokens"], 50)
        self.assertEqual(self.room.d["limits"], limits)


if __name__ == "__main__":
    unittest.main()
