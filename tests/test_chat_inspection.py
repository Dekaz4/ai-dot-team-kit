"""A chat request inspects this room's committed code without asking for an upload."""
import json
from pathlib import Path
import tempfile
import unittest

from demo import fixture, git
from dotchat import consult
from dotchat.runtime import Supervisor, spool
from dotchat.store import StoreDB, safe
from dotchat.webapp import ChatBackend
from dotkit.cli import dispatch


CORRECTION = "Pero el proyecto lo tienes que revisar tú cuando te lo digo, no cuando pulse el botón"
MISSING = ("En este chat no tengo acceso al repositorio. Si adjuntas el proyecto, "
           "revisaré el código sin modificarlo y propondré mejoras.")


class ChatInspection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = self.repo = Path(tmp.name) / "repo"
        repo.mkdir()
        req = fixture(repo)
        req.pop("task")
        dispatch(repo, "adopt", req)
        (repo / "api.py").write_text("def private_name(items=[]):\n    return items\n")
        git(repo, "commit", "-qam", "Deterministic finding")
        self.head = git(repo, "rev-parse", "HEAD")
        (repo / "api.py").write_text("uncommitted = 1\n")
        db = StoreDB(Path(tmp.name) / "private")
        self.addCleanup(db.close)
        db.set_prefs(delegated=True, auto_work=True)
        self.room = db.register(repo)
        for name, role in (("Alex", "backend"), ("Lúa", "review"), ("Vega", "frontend")):
            self.room.attach(db.member(name, role, "bridge", model="test"))
        self.vega = self.room.d["members"][-1]
        self.sv = Supervisor()

    def test_correction_gets_evidence_and_debate_without_modifying_git(self):
        room = self.room
        message = self.sv.send(room, CORRECTION)
        for i, reply in enumerate((MISSING, "Hay que vigilar el estado compartido.", "Propongo usar None.")):
            job = room.d["job"]
            self.assertEqual(job["consult"]["step"], i)
            self.assertFalse(job["consult"]["execute"])
            self.assertFalse(job["consult"]["delegated_search"])
            self.assertEqual(job["sha"], self.head)
            self.assertIn("mutable", job["prompt"])
            for secret in ("private_name", "uncommitted", "api.py"):
                self.assertNotIn(secret, job["prompt"])
            run = job["run"]
            spool(room, run, "response").write_text(json.dumps(dict(run=run, request=run, text=reply)))
            self.sv.tick(room)
        inspections = [e for e in room.events() if e.get("inspection")]
        self.assertEqual([(e["revision"], e["path"]) for e in inspections], [(self.head, "api.py")])
        debate = [e for e in room.events() if e.get("consult_for") == message]
        self.assertEqual(len(debate), 3)
        self.assertNotIn("adjuntas", debate[0]["text"])
        self.assertIsNone(room.status()["task"])
        self.assertIsNone(room.d.get("permission"))
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.head)
        self.assertEqual((self.repo / "api.py").read_text(), "uncommitted = 1\n")

    def test_contextual_reply_recovers_after_old_access_and_menu_messages(self):
        room = self.room
        self.assertFalse(consult.conversation_request(room, "eso"))
        unrelated = room.event("Vega", "El módulo de pagos tiene dos rutas.", member=self.vega)
        self.assertFalse(consult.conversation_request(room, "es sobre este propio repositorio"))
        room.event("Vega", "Para inspeccionar el proyecto, abre el menú + y elige «Revisar sin hacer cambios».",
                   member=self.vega)
        self.assertTrue(consult.conversation_request(room, "eso"))
        room.human(CORRECTION)
        target = room.event("Vega", MISSING, member=self.vega)
        self.assertFalse(consult.conversation_request(room, "eso", unrelated))
        self.assertFalse(consult.conversation_request(room, "No lo revises"))
        self.sv.send(room, "es sobre este propio repositorio", reply=target)
        self.assertEqual(room.d["job"]["mid"], self.vega)
        self.assertFalse(room.d["job"]["consult"]["execute"])
        self.assertTrue(any(e.get("inspection") for e in room.events()))

    def test_named_review_respects_ongoing_work_and_explicit_recipient(self):
        self.sv.send(self.room, "@Vega, ¿puedes revisar este repo?")
        job = self.room.d["job"]
        self.assertEqual(job["mid"], self.vega)
        self.assertFalse(job["consult"]["execute"])
        last = self.room.last_human()
        with self.assertRaisesRegex(ValueError, "intervención pendiente"):
            self.sv.send(self.room, CORRECTION)
        self.assertEqual(last, self.room.last_human())
        self.assertIs(job, self.room.d["job"])

    def test_local_result_survives_insufficient_round_allowance(self):
        self.room.limits(2, 60, 100, 200)
        self.sv.send(self.room, "@Dekaz, quiero que analices el repositorio de esta sala")
        self.assertEqual(self.room.d["count"], 0)
        self.assertIsNone(self.room.d["job"])
        self.assertEqual(self.room.events()[-2]["revision"], self.head)
        self.assertIn("Nuevo debate", self.room.events()[-1]["text"])

    def test_profile_readme_with_a_slug_is_reviewed_without_calls_or_retry(self):
        git(self.repo, "rm", "-f", "--", "api.py")
        (self.repo / "README.md").write_text(
            "# Perfil\n[API](https://example.invalid/rapidapi/api/task-example-documentation)\n",
            encoding="utf8")
        (self.repo / "avatar.jpg").write_bytes(b"\xff\xd8\x00\xff\xd9")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "Documentation and image only")
        head = git(self.repo, "rev-parse", "HEAD")

        message = self.sv.send(self.room, "Busca mejoras")
        end = self.room.events()[-1]
        self.assertEqual((end["completed_for"], end["path"], end["revision"]), (message, "README.md", head))
        self.assertIn("Revisión de documentación", end["text"])
        self.assertEqual(self.room.d["count"], 0)
        self.assertIsNone(self.room.d.get("draft"))
        backend = ChatBackend(self.room.store)
        state = backend.serialize_room(self.room)
        self.assertIsNone(state["retry"])
        self.assertEqual(next(event["receipt"] for event in state["events"] if event["id"] == message), "local")

class ReadOnlyIntent(unittest.TestCase):
    def test_standalone_key_is_still_filtered_in_text_and_urls(self):
        marker = "sk-" + "x" * 24
        for value in (marker, "OPENAI_API_KEY=" + marker, "https://example.invalid/?access=" + marker):
            with self.assertRaisesRegex(ValueError, "credencial"):
                safe(value)

    def test_review_phrases_do_not_authorize_changes(self):
        for text in (CORRECTION, "@Vega revisa el repo", "¿Podéis revisar todo el código?",
                     "Revisad el proyecto sin hacer cambios", "Haz una revisión del repositorio",
                     "Analiza el proyecto a fondo", "¿Puedes revisar el código y decirme qué cambiarías?"):
            self.assertTrue(consult.requested(text), text)
            self.assertFalse(consult.delegation_requested(text), text)
            self.assertFalse(consult.execute_requested(text), text)
        for text in ("No revises el proyecto", "¿Cómo puedo revisar el repositorio?", "Revisa el repo mañana",
                     "Revisa el repo si te doy permiso", "Me explicas cómo revisar el código",
                     "@Vega mejora esto", "No quiero que analices este proyecto", "¿Has revisado el proyecto?"):
            self.assertFalse(consult.requested(text), text)

    def test_unsupported_claims_never_redirect_to_a_button(self):
        self.assertNotIn("menú", consult.chat_text(None, None, "He ejecutado las pruebas."))
        self.assertNotIn("adjuntas", consult.chat_text(None, None, MISSING))
