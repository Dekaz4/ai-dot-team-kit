"""Real Git and SQLite. The bridge replaces only model answers."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from demo import fixture, git
from dotkit.cli import dispatch
from dotchat.store import StoreDB
from dotchat.runtime import Supervisor, spool
from dotchat import automation, consult
from dotchat.webapp import ChatBackend


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        req = fixture(self.repo)
        req.pop("task")
        dispatch(self.repo,"adopt",req)
        self.db = StoreDB(Path(tmp.name) / "private")
        self.addCleanup(lambda: self.db.close())
        self.r = self.db.register(self.repo)
        self.sv = Supervisor()
        self.a = self.db.member("Vega", "backend", "bridge", model="fake")
        self.b = self.db.member("Lua", "review", "bridge", model="fake")
        self.r.attach(self.a)
        self.r.attach(self.b)
        self.code = "import subprocess\ndef first():\n    return subprocess.run(['example'], capture_output=True)\n"
        (self.repo / "api.py").write_bytes(self.code.encode("utf8"))
        git(self.repo,"commit","-qam","test target")
        self.head = git(self.repo,"rev-parse","HEAD")

    def answer(self, value=None, **meta):
        j = self.r.d["job"]
        run = j["run"]
        text = value if isinstance(value,str) else json.dumps(value)
        spool(self.r,run,"response").write_text(json.dumps(dict(run=run,request="stub-"+run,text=text,**meta)))
        self.sv.tick(self.r)

    def until(self, phase):
        for _ in range(6):
            w = self.r.d.get("work") or {}
            j = self.r.d["job"] or {}
            if phase == "close" and w.get("presented") or j.get("phase") == phase and j["state"]=="calling":
                return j
            self.sv.tick(self.r)
        self.fail(str((w.get("halt"), j.get("error"), self.r.events()[-1]["text"])))

    def begin(self):
        self.sv.send(self.r, "Mejorad este proyecto")
        self.answer("@Lua, ¿cómo probarías el caso lento?")
        self.answer("@Vega, comprueba el retorno.")
        self.answer("Propongo acotar la espera.")
        p = self.r.d["permission"]
        self.assertEqual(p["path"],"api.py")
        self.assertNotIn("secret", json.dumps(ChatBackend(self.db).serialize_room(self.r)))
        with self.assertRaises(ValueError):
            automation.start(self.r,authorize=True,sha=self.head,path="wrong.py")
        automation.start(self.r,authorize=True,sha=self.head,path=p["path"])
        return self.until("execute")

    def patch(self, num):
        self.answer(dict(text="Propuesta",content=self.code.replace("True)","True, timeout="+str(num)+")")))

    def delegated_debate(self, objection=False):
        self.db.set_prefs(auto_work=True, delegated=True)
        self.sv.send(self.r, "Busca mejoras")
        self.assertTrue(self.r.d["job"]["consult"]["delegated_search"])
        self.answer("@Lua, ¿qué indicio priorizarías?")
        self.answer("[REVISAR] Falta comprobar la compatibilidad." if objection else "Acotaría la llamada lenta.")
        self.answer("La primera opción es comprobable.")
        self.assertIsNone(self.r.d.get("permission"))

    def test_delegated_search_reviews_and_integrates_only_the_checked_revision(self):
        self.delegated_debate()
        self.assertTrue(self.r.d["work"]["delegated"])
        self.assertEqual(self.until("execute")["mid"], self.a)
        self.patch(10)
        review = self.until("verify")
        self.assertEqual(review["mid"], self.b)
        self.assertEqual(git(self.repo,"rev-parse","HEAD"), self.head)
        self.answer(dict(text="Correcto", decision="approve", sha=review["sha"]))
        for _ in range(4):
            if not self.r.d["work"]:
                break
            self.sv.tick(self.r)
        self.assertIsNone(self.r.d["work"])
        self.assertEqual(git(self.repo,"rev-parse","HEAD"), review["sha"])
        self.assertEqual(self.r.status()["last_closure"]["approved"], review["sha"])
        self.assertFalse(any("El permiso vale" in e["text"] or "Preparar mejora" in e["text"] for e in self.r.events()))

    def test_delegated_scope_change_stays_on_branch(self):
        self.delegated_debate()
        self.until("execute")
        self.answer(dict(text="Ajuste", content=self.code.replace("True)", "True, timeout=10)") + "other = 42\n"))
        review = self.until("verify")
        self.answer(dict(text="Aprobado", decision="approve", sha=review["sha"]))
        self.until("close")
        info = ChatBackend(self.db).serialize_room(self.r)["automation"]
        self.assertTrue(info["can_integrate"])
        self.assertIn("impact_reason", self.r.d["work"])
        self.assertEqual(git(self.repo,"rev-parse","HEAD"), self.head)
        count = len(self.r.events())
        with patch("dotchat.impact.assess", return_value=(True, "Revisión de alcance")) as assess:
            self.assertFalse(self.sv.tick(self.r))
            assess.assert_not_called()
            # Older versions recorded a presentation but no policy decision.
            self.r.d["work"].pop("impact_checked")
            self.assertTrue(self.sv.tick(self.r))
            self.assertFalse(self.sv.tick(self.r))
            assess.assert_called_once()
        self.assertEqual(len(self.r.events()), count)
        self.assertEqual(git(self.repo,"rev-parse","HEAD"), self.head)

    def test_delegation_rechecks_already_presented_revision_without_another_turn(self):
        self.begin()
        self.patch(10)
        review = self.until("verify")
        self.answer(dict(text="Aprobado", decision="approve", sha=review["sha"]))
        self.until("close")
        self.assertTrue(ChatBackend(self.db).serialize_room(self.r)["automation"]["can_integrate"])
        self.assertFalse(self.sv.tick(self.r))
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.head)
        self.db.set_prefs(auto_work=True, delegated=True)
        info = ChatBackend(self.db).serialize_room(self.r)["automation"]
        self.assertTrue(info["active"])
        self.assertFalse(info["can_integrate"])
        with patch.object(self.sv, "begin", side_effect=AssertionError("No se debe repetir una llamada")):
            self.assertTrue(self.sv.tick(self.r))
            self.assertFalse(self.sv.tick(self.r))
        self.assertIsNone(self.r.d["work"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), review["sha"])
        self.assertEqual(self.r.status()["last_closure"]["approved"], review["sha"])

    def test_review_objection_stops_delegated_work(self):
        self.delegated_debate(objection=True)
        self.assertIsNone(self.r.d["work"])
        self.assertIsNone(self.r.d["draft"])
        self.assertIn("Aplazo", self.r.events()[-1]["text"])
        self.assertEqual(self.r.d["count"], 3)

    def test_second_search_never_interrupts_work_and_revocation_stops_the_next_call(self):
        self.delegated_debate()
        job = self.until("execute")
        message = self.r.last_human()
        for query in ("Busca mejoras", "Revisa el código"):
            with self.assertRaisesRegex(ValueError, "conserva el turno"):
                self.sv.send(self.r, query)
        self.assertEqual(message, self.r.last_human())
        self.db.set_prefs(delegated=False)
        self.patch(10)
        self.assertEqual(self.r.d["job"]["run"], job["run"])
        self.assertEqual(self.r.d["job"]["state"], "ready")
        self.assertFalse(self.r.d["work"]["auto"])
        self.assertFalse(self.sv.tick(self.r))
        self.assertEqual(git(self.repo,"rev-parse","HEAD"), self.head)

    def test_delegation_respects_read_only_and_saved_revocation(self):
        self.db.set_prefs(auto_work=True, delegated=True)
        self.sv.send(self.r, "Solo revisa el código")
        for text in ("Consulta", "Riesgo", "Propuesta"):
            self.answer(text)
        self.assertIsNone(self.r.d["work"])
        self.assertIsNone(self.r.d.get("permission"))
        self.db.set_prefs(delegated=False)
        self.sv.send(self.r, "Dale")
        self.assertEqual(self.r.d["permission"]["path"], "api.py")
        self.db.set_prefs(delegated=True)
        automation.accept_pending(self.r)
        self.assertTrue(self.r.d["work"]["delegated"])
        self.assertIsNone(self.r.d.get("permission"))

    def test_followups_use_the_inspection_and_keep_file_permission_explicit(self):
        message = self.sv.send(self.r, "Compruébalo entonces")
        self.assertEqual(self.r.d["job"]["consult"]["message"], message)
        self.answer("@Lua, ¿cómo probarías el caso lento?")
        self.answer("@Vega, comprueba el retorno.")
        self.answer("Propongo acotar la espera.")
        self.assertIsNone(self.r.d["work"])
        self.assertIsNone(self.r.d.get("permission"))
        self.assertIsNone(automation.progress(self.r, "¿Implementa eso?"))
        count = self.r.d["count"]

        quoted = self.r.events()[-1]["id"]
        self.sv.send(self.r, "Vale", reply=quoted)
        self.assertEqual(self.r.events()[-1]["reply"], quoted)
        self.assertEqual(self.r.last_human(), message)
        self.sv.send(self.r, "Compruébalo entonces")
        self.assertIn("Inspección local en api.py", self.r.events()[-1]["text"])
        self.sv.send(self.r, "Dale")
        permission = self.r.d["permission"]
        self.assertEqual(permission["path"], "api.py")
        self.sv.send(self.r, "Adelante")
        self.assertIn("Autorizar este archivo y continuar", self.r.events()[-1]["text"])
        self.assertEqual(self.r.d["permission"], permission)
        self.assertEqual(self.r.d["count"], count)
        self.assertIsNone(self.r.d["job"])
        self.assertIsNone(self.r.status()["task"])

    def test_withdrawn_assignment_is_skipped_before_another_call(self):
        (self.repo / "api.py").write_text(
            self.code + "\ndef second():\n    subprocess.run(['another'])\n", encoding="utf-8"
        )
        git(self.repo, "commit", "-qam", "another finding")
        sha = git(self.repo, "rev-parse", "HEAD")
        report = consult.inspect(self.repo, sha)
        self.assertEqual(report["symbol"], "first")
        self.r.start(report["title"], report["criteria"], ["backend"], report["path"],
                     {"backend": self.a, "review": self.b})
        self.sv.stop(self.r)
        automation.withdraw(self.r, sha, "Se retira el encargo", True)
        _, state = self.r.state()
        self.assertEqual(state["withdrawn"][-1]["reviews"], [])

        message = self.r.human("Mejorad este proyecto")
        turn = consult.team(self.r, message)
        self.assertEqual(turn["report"]["symbol"], "second")

        # A draft persisted by the previous version can still contain the retired report.
        self.r.d.update(draft=dict(turn, report=report), permission={"path": report["path"]})
        automation.start(self.r)
        self.assertIsNone(self.r.d["draft"])
        self.assertIsNone(self.r.d["permission"])
        self.assertIsNone(self.r.d["work"])
        self.assertIsNone(self.r.d["job"])
        self.assertIsNone(self.r.status()["task"])

        self.r.d["draft"] = turn
        automation.start(self.r)
        permission = self.r.d["permission"]
        automation.start(self.r, authorize=True, sha=permission["sha"], path=permission["path"])
        self.assertEqual(self.r.status()["task"]["title"], turn["report"]["title"])

    def test_order_rejection_correction_and_confirmed_fast_forward(self):
        job = self.begin()
        before = self.r.last_human(), self.r.d["count"], job["run"]
        status = self.sv.send(self.r, "Dekaz, ¿cómo va?")
        self.assertEqual(self.r.events()[-1]["reply"], status)
        self.assertIn("@Vega", self.r.events()[-1]["text"])
        self.assertEqual(before, (self.r.last_human(), self.r.d["count"], self.r.d["job"]["run"]))
        self.assertEqual(job["mid"],self.a)
        self.assertEqual(json.loads(job["prompt"])["finding"]["symbol"],"first")
        self.patch(8)
        audit = self.until("verify")
        self.assertTrue(json.loads(audit["prompt"])["local_checks"]["tested"])
        self.assertEqual(audit["mid"],self.b)
        self.answer(dict(text="Usa quince segundos",decision="reject",sha=audit["sha"]))
        correction = self.until("execute")
        self.assertIn("quince", json.loads(correction["prompt"])["last_feedback"]["text"])
        self.patch(15)
        second = self.until("verify")
        self.assertEqual(second["mid"], self.b)
        self.assertNotEqual(audit["sha"], second["sha"])
        self.answer(dict(text="Correcto",decision="approve",sha=second["sha"]))
        self.until("close")
        self.assertEqual(git(self.repo,"rev-parse","HEAD"), self.head)
        info = ChatBackend(self.db).serialize_room(self.r)["automation"]
        self.assertTrue(info["can_integrate"])
        extra = self.repo / "local.txt"
        extra.write_text("unrelated")
        self.assertFalse(ChatBackend(self.db).serialize_room(self.r)["automation"]["can_integrate"])
        with self.assertRaises(ValueError):
            automation.integrate(self.r,second["sha"])
        extra.unlink()
        with self.assertRaises(ValueError):
            automation.integrate(self.r,audit["sha"])
        automation.integrate(self.r,second["sha"])
        self.assertEqual(git(self.repo,"rev-parse","HEAD"),second["sha"])
        self.assertIsNone(self.r.status()["task"])
        with self.assertRaises(ValueError):
            automation.integrate(self.r,second["sha"])

    def test_advice_read_only_rejoins_same_task(self):
        self.begin()
        self.answer({"ask":{"skill":"Procesos externos","reason":"Revisar bloqueo de proceso",
                            "question":"¿Cómo acoto la espera sin perder la salida?","delivery":"Proponer un ensayo"}})
        advisor = self.until("advice")
        self.assertNotIn(advisor["mid"],self.r.d["members"])
        self.assertNotIn("source", json.loads(advisor["prompt"]))
        self.assertEqual(self.r.status()["running"][0]["advice"], advisor["advisor"])
        self.answer("Mantén capture_output y añade timeout.")
        job = self.until("execute")
        self.assertEqual(self.a,job["mid"])
        self.assertIn("capture_output",json.loads(job["prompt"])["advice"][0])
        self.assertEqual(self.r.current()["head"],self.head)
        self.assertEqual(len(self.r.d["specialists"]),1)

    def test_review_uses_the_full_diff(self):
        self.begin()
        note = "".join("    # Datos de prueba para contrastar la cobertura del diff.\n" for _ in range(600))
        candidate = self.code.replace("    return", note + "    # final del diff\n    return").replace("True)", "True, timeout=8)")
        self.answer({"text": "Propuesta", "content": candidate})
        audit = self.until("verify")
        prompt = json.loads(audit["prompt"])
        self.assertGreater(len(prompt["diff"]), 28000)
        self.assertIn("+    # final del diff", prompt["diff"])
        self.assertNotIn("source", prompt)

    def test_review_retry_reserves_the_actual_route_size(self):
        self.begin()
        self.patch(8)
        audit = self.until("verify")
        self.assertEqual(audit["max_tokens"], 1500)
        audit["max_tokens"] = 1400  # Receipt from the previous routing policy.
        self.r.d["limits"]["total"] = self.r.d["reserved"] + 1450
        self.answer(error="Respuesta truncada", error_kind="length", tokens=5)
        self.assertEqual(self.r.d["work"]["retry_for"], audit["run"])
        new_audit = self.until("verify")
        self.assertEqual(new_audit["max_tokens"], 1400)
        self.assertNotEqual(new_audit["run"], audit["run"])

    def test_incomplete_bounded_retry_and_wrong_change(self):
        initial = self.begin()
        self.answer(error="Respuesta truncada",error_kind="length",tokens=22,cost_usd=0.02)
        nxt = self.until("execute")
        self.assertNotEqual(nxt["run"],initial["run"])
        self.assertTrue(nxt["compact_retry"])
        self.assertLessEqual(nxt["max_tokens"], initial["max_tokens"])
        self.assertEqual(self.db.get_budget_summary()["spent_usd"],0.02)
        self.answer(dict(text="No arregla",content=self.code+"# solo un comentario\n"))
        self.assertEqual(self.r.d["job"]["state"],"error")
        self.assertEqual(self.r.current()["head"],self.head)
        self.assertFalse(git(self.repo, "branch","--list","chat/*"))
        calls = self.r.d["count"]
        self.sv.tick(self.r)
        self.assertEqual(self.r.d["count"],calls)

    def test_other_runs_error_cannot_trigger_a_retry(self):
        job = self.begin()
        before = self.r.d["count"]
        body = dict(run="different-run", request="stale", error="old limit", error_kind="length", tokens=500)
        spool(self.r,job["run"],"response").write_text(json.dumps(body))
        self.sv.tick(self.r)
        self.sv.tick(self.r)
        self.assertEqual(self.r.d["job"]["error_kind"], "interrupted")
        self.assertEqual(job["run"], self.r.d["job"]["run"])
        self.assertEqual(before, self.r.d["count"])
        self.assertFalse(self.r.d["work"]["auto"])

    def test_partial_receipt_never_triggers_duplicate_work(self):
        job = self.begin()
        before = self.r.d["count"]
        spool(self.r,job["run"],"response").write_text('{"run":')
        self.sv.tick(self.r)
        self.sv.tick(self.r)
        self.assertEqual(self.r.d["job"]["error_kind"], "interrupted")
        self.assertEqual(before, self.r.d["count"])
        self.assertFalse(self.r.d["work"]["auto"])

    def test_question_cannot_start_work(self):
        self.sv.send(self.r, "¿Puedes mejorar este proyecto?")
        for text in ("@Lua, revisa","@Vega, de acuerdo","He ejecutado todas las pruebas"):
            self.answer(text)
        self.assertFalse(self.r.d.get("permission"))
        self.assertFalse(self.r.d.get("work"))
        self.assertIsNone(self.r.status()["task"])
        self.assertNotIn("He ejecutado", self.r.events()[-2]["text"])
