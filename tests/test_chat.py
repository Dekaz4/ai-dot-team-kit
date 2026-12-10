"""The providers here are test doubles. Git, SQLite and child processes are real."""
import json
from concurrent.futures import ThreadPoolExecutor
import os
import socket
import urllib.error
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from demo import fixture, git
from dotkit.cli import dispatch
from dotchat.gitops import source
from dotchat.store import StoreDB
from dotchat.runtime import Supervisor, spool, discard, pending_retry
from dotchat.providers import diagnosis


class ChatTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.db = StoreDB(self.home / "private")
        self.addCleanup(lambda: self.db.close())
        self.sv = Supervisor()
        self.r = self.register("first")
        self.a = self.db.member("Alpha", "backend", "bridge", "DEFAULT", "Test", "Desarrolla")
        self.b = self.db.member("Beta", "review", "bridge", "DEFAULT", "Test", "Revisa")
        self.r.attach(self.a)
        self.r.attach(self.b)

    def register(self, name):
        repo = self.home / name
        repo.mkdir()
        req = fixture(repo)
        req.pop("task")
        dispatch(repo, "adopt", req)
        return self.db.register(repo)

    def reset(self):
        key = self.r.id
        self.db.close()
        self.db = StoreDB(self.home / "private")
        self.r = self.db.rooms[key]

    def test_concurrent_spend_counts_each_turn_once_and_rolls_back_on_save_failure(self):
        run_ids = [f"turn-{n}" for n in range(10)] * 2
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda rid: self.db.record_run_spend(rid, tokens=11, model="free"), run_ids))
        with patch.object(self.r, "_save", side_effect=RuntimeError("interrupted")), self.assertRaises(RuntimeError):
            self.db.record_run_spend("interrupted", tokens=3, room=self.r)
        self.assertEqual(self.db.get_budget_summary()["tokens"], 110)
        self.reset()
        self.db.record_run_spend("interrupted", tokens=3, room=self.r)
        self.db.record_run_spend(run_ids[0], tokens=11)
        summary = self.db.get_budget_summary()
        self.assertEqual((summary["calls"], summary["tokens"]), (11, 113))

    def start(self):
        self.r.start("Validar", ["Cero válido", "Rechazar negativos"], ["backend"], "api.py",
                     {"backend": self.a, "review": self.b})
        self.r.coordinate()

    def receipt(self, value):
        job = self.r.d["job"]
        run = job["run"]
        result = dict(run=run, request="stub-"+run, text=json.dumps(value) if isinstance(value, dict) else value)
        spool(self.r, run, "response").write_text(json.dumps(result), encoding="utf8")

    def propose(self, code):
        self.sv.begin(self.r, operational=True)
        self.receipt(dict(text="Cambio", content=code))
        self.sv.tick(self.r)
        self.assertEqual(self.r.d["job"]["state"], "ready")

    def review(self, verdict, sha=None):
        self.sv.begin(self.r, operational=True)
        job = self.r.d["job"]
        self.receipt(dict(text="Revisión", decision=verdict, sha=sha or job["sha"]))
        self.sv.tick(self.r)

    def test_cross_talk_intervention_restart_and_isolation(self):
        other = self.register("second")
        other.attach(self.a)
        item = other.human("Privado de otro grupo")
        with self.assertRaises(ValueError):
            self.r.human("Respuesta", item)
        self.sv.send(self.r, "@Alpha @Beta proponer")
        self.r.human("Conservar los decimales")
        self.receipt("Prueba con -0,5")
        self.reset()
        self.sv.tick(self.r)
        prompt = self.r.d["job"]["prompt"]
        self.assertIn("decimales", prompt)
        self.assertIn("-0,5", prompt)
        self.assertNotIn("Privado", prompt)
        self.receipt("Comprobado")
        self.sv.tick(self.r)
        self.reset()
        self.assertFalse(self.sv.tick(self.r))
        self.assertEqual([x["author"] for x in self.r.events() if x.get("member")], ["Alpha", "Beta"])
        with self.assertRaises(ValueError):
            self.db.register(self.r.root)

    def test_normal_message_reply_and_mentions(self):
        self.r.d["members"].reverse()
        original = self.sv.send(self.r, "Hola, ¿cómo va?")
        job = self.r.d["job"]
        self.assertEqual((self.a, original, None), (job["mid"], job["reply"], job["phase"]))
        self.assertEqual(self.r.d["count"], 1)
        self.assertIsNone(self.r.status()["task"])
        self.assertEqual(json.loads(job["prompt"])["conversation"][-1]["text"], "Hola, ¿cómo va?")
        self.receipt("Probar el caso del cero.")
        self.sv.tick(self.r)
        self.assertIsNone(self.r.d["job"])
        self.sv.send(self.r, "@Beta revisa")
        self.receipt("Correcto.")
        self.sv.tick(self.r)
        target = self.r.events()[-1]["id"]
        self.sv.send(self.r, "¿Por qué?", target)
        self.assertEqual(self.r.d["job"]["mid"], self.b)
        self.assertEqual(json.loads(self.r.d["job"]["prompt"])["conversation"][-1]["reply"], target)
        self.receipt("Acepta cero.")
        self.sv.tick(self.r)
        self.sv.send(self.r, "@Alpha sigue", target)
        self.assertEqual(self.r.d["job"]["mid"], self.a)

    def test_failed_delivery_retry_does_not_duplicate_or_bypass_limits(self):
        self.r.limits(2, 60, 100, 200)
        original = self.r.human("¿Cómo va?")
        self.sv.retry(self.r, original)
        with self.assertRaises(ValueError):
            self.sv.retry(self.r, original)
        job = self.r.d["job"]
        spool(self.r, job["run"], "response").write_text(json.dumps(
            dict(run=job["run"], request="failed", error="HTTP 429")), encoding="utf8")
        self.sv.tick(self.r)
        self.assertIsNone(self.r.d["job"])
        self.assertTrue(self.r.events()[-1]["notice"])
        self.assertIn("HTTP 429", self.r.events()[-1]["text"])
        self.reset()
        self.sv.retry(self.r, original)
        self.assertNotEqual(self.r.d["job"]["run"], job["run"])
        self.receipt("Entregado")
        self.sv.tick(self.r)
        with self.assertRaises(ValueError):
            self.sv.retry(self.r, original)
        self.assertEqual([e["id"] for e in self.r.events() if e.get("human")], [original])
        self.sv.send(self.r, "Otra cosa")
        self.assertIn("intervenciones", self.r.events()[-1]["text"])
        self.assertEqual(self.r.d["count"], 2)
        self.assertIsNone(self.r.d["job"])

    def test_paused_empty_unknown_and_no_key(self):
        self.sv.send(self.r, "@Ausente no lo reenvíes")
        self.assertIn("desconocida", self.r.events()[-1]["text"])
        self.sv.stop(self.r)
        self.sv.send(self.r, "No arrancar")
        self.assertIn("detenido", self.r.events()[-1]["text"])
        self.sv.resume(self.r)
        self.r.d["members"] = []
        self.sv.send(self.r, "Hola")
        self.assertIn("Añadir agente", self.r.events()[-1]["text"])
        mid = self.db.member("Lúa", "review", "openrouter", "SINCLAVE", "test", "Revisa")
        self.r.attach(mid)
        with patch.dict(os.environ, {"OPENROUTER_SINCLAVE_API_KEY": ""}):
            self.sv.send(self.r, "@LÚA prueba")
        self.assertIn("OPENROUTER_SINCLAVE_API_KEY", self.r.events()[-1]["text"])
        self.assertIsNone(self.r.d["job"])
        self.assertEqual(self.r.d["count"], 0)

    def test_diagnosis_does_not_leak_request(self):
        for error, marker in [(urllib.error.URLError(socket.gaierror(11001, "sensitive")), "DNS"),
                              (urllib.error.HTTPError("sensitive", 401, "sensitive", {}, None), "401"),
                              (TimeoutError("sensitive"), "espera")]:
            self.assertIn(marker, diagnosis(error))
            self.assertNotIn("sensitive", diagnosis(error))

    def test_ordinary_followup_preserves_queue_and_stop(self):
        self.sv.send(self.r, "@Alpha @Beta propuesta")
        self.sv.send(self.r, "Una aclaración")
        self.assertEqual([item["mid"] for item in self.r.d["queue"]], [self.b, self.a])
        self.receipt("Primera propuesta")
        self.sv.tick(self.r)
        self.assertEqual(self.r.d["job"]["mid"], self.b)
        self.assertIn("Una aclaración", self.r.d["job"]["prompt"])
        self.sv.stop(self.r)
        self.assertFalse(self.sv.tick(self.r))
        self.assertEqual(self.r.d["queue"], [])

    def test_retry_second_message_after_first_agent_response(self):
        first = self.sv.send(self.r, "¿Qué opinas?")
        second = self.sv.send(self.r, "@Beta dime qué opinas")
        self.receipt("Mi propuesta")
        self.reset()
        self.sv.tick(self.r)
        self.assertEqual(self.r.events()[-1]["reply"], first)
        self.assertEqual(self.r.d["job"]["reply"], second)
        self.check_failed_second(second)

    def test_retry_only_failed_member_in_round(self):
        original = self.sv.send(self.r, "@Alpha @Beta propuesta")
        self.receipt("Propuesta de Alpha")
        self.sv.tick(self.r)
        self.assertEqual(self.r.d["job"]["reply"], original)
        self.check_failed_second(original)

    def check_failed_second(self, original):
        run = self.r.d["job"]["run"]
        spool(self.r, run, "response").write_text(json.dumps(
            dict(run=run, request="failed", error="HTTP 429")), encoding="utf8")
        self.sv.tick(self.r)
        self.reset()
        self.assertEqual(pending_retry(self.r), (original, self.b))
        self.sv.retry(self.r, original)
        self.assertEqual(self.r.d["job"]["mid"], self.b)
        self.assertEqual(self.r.d["job"]["reply"], original)
        self.assertFalse(self.r.d["queue"])
        self.receipt("Respuesta de Beta")
        self.sv.tick(self.r)
        self.assertIsNone(pending_retry(self.r))
        self.assertEqual(self.r.d["count"], 3)
        self.assertEqual([e["member"] for e in self.r.events() if e.get("member")], [self.a, self.b])

    def test_consultation_round_is_local_bounded_and_retriable(self):
        repo = Path(self.r.root)
        (repo / "api.py").write_text("def private_name(n=[]):\n    return n\n")
        git(repo, "commit", "-qam", "Prueba")
        sha = git(repo, "rev-parse", "HEAD")
        (repo / "api.py").write_text("uncommitted = 1\n")
        self.r.d["members"].reverse()
        self.r.human("contexto_anterior")
        original = self.sv.send(self.r, "Mejora esto")
        job = self.r.d["job"]
        self.assertEqual((job["mid"], job["sha"]), (self.a, sha))
        self.assertIn("@Beta", job["prompt"])
        self.assertNotIn("contexto_anterior", job["prompt"])
        self.receipt("@Beta revisa el proyecto")
        self.sv.tick(self.r)
        job = self.r.d["job"]
        self.assertEqual(self.b, job["mid"])
        self.assertIn("@Beta revisa", job["prompt"])
        self.assertIn("mutable", job["prompt"])
        for private in ("private_name", "api.py", "uncommitted", "README", "contexto_anterior"):
            self.assertNotIn(private, job["prompt"])
        spool(self.r, job["run"], "response").write_text(json.dumps(
            dict(run=job["run"], request="failed", error="HTTP 429")))
        self.sv.tick(self.r)
        self.reset()
        self.assertEqual(pending_retry(self.r), (original, self.b))
        self.sv.retry(self.r, original)
        self.assertEqual(self.b, self.r.d["job"]["mid"])
        self.receipt("@Alpha evita compartir listas")
        self.sv.tick(self.r)
        self.assertIn("@Alpha evita compartir listas", self.r.d["job"]["prompt"])
        self.receipt("Usar estado independiente.")
        self.sv.tick(self.r)
        events = [e for e in self.r.events() if e.get("consult_for") == original]
        self.assertEqual([self.a, self.b, self.a], [e["member"] for e in events])
        self.assertEqual([original, events[0]["id"], events[1]["id"]], [e["responds_to"] for e in events])
        self.assertEqual(1, sum(e["author"] == "Inspección local" for e in self.r.events()))
        self.assertIsNone(self.r.d["job"])
        self.assertIsNone(self.r.status()["task"])
        self.assertIsNone(pending_retry(self.r))
        draft = self.r.d["draft"]
        self.assertEqual(draft["report"]["path"], "api.py")
        self.assertEqual(4, self.r.d["count"])
        self.assertEqual(sha, git(repo, "rev-parse", "HEAD"))
        git(repo, "commit", "-qam", "Otra versión")
        with self.assertRaisesRegex(ValueError, "caducado"):
            self.r.start("Cambio", ["Caso"], ["backend"], "api.py", {"backend": self.a, "review": self.b}, draft)

    def test_consultation_other_project_custom_roles_and_connector(self):
        from dotkit.selection import CATALOG
        repo = self.home / "second"
        repo.mkdir()
        req = fixture(repo)
        req.pop("task")
        git(repo, "branch", "-m", "stable")
        req["brief"].update(project="Otra aplicación", target="stable", exclude=["review", "backend"],
                            catalog={"auditoria": CATALOG["review"], "servicio": CATALOG["backend"]})
        dispatch(repo, "adopt", req)
        r = self.db.register(repo)
        lead = self.db.member("Andrea", "servicio", "ollama", "DEFAULT", "Local", "Implementa")
        reviewer = self.db.member("Noa", "auditoria", "ollama", "EQUIPO", "Otro", "Revisa")
        for mid in (self.a, self.b, reviewer, lead):
            r.attach(mid)
        self.r.human("privado_del_primero")
        with patch("dotchat.runtime.launch") as proc:
            proc.return_value.pid = 1
            proc.return_value.poll.return_value = 0
            self.sv.send(r, "sigue mejorando esto")
            for mid in (lead, reviewer, lead):
                job = r.d["job"]
                self.assertEqual(mid, job["mid"])
                self.assertNotIn("privado_del_primero", job["prompt"])
                spool(r, job["run"], "response").write_text(json.dumps(dict(text="Intervención")))
                self.sv.tick(r)
        self.assertEqual(3, proc.call_count)
        self.assertEqual(0, self.r.d["count"])
        self.assertTrue(r.d["draft"]["report"]["editable"])
        self.assertIsNone(r.status()["task"])

    def test_consultation_missing_profile_limits_explicit_and_stop(self):
        self.r.d["members"].remove(self.b)
        self.sv.send(self.r, "Revisa el código")
        self.assertIn("review", self.r.events()[-1]["text"])
        self.r.attach(self.b)
        self.r.limits(2, 60, 100, 200)
        self.sv.send(self.r, "Mejora esto")
        self.assertIn("Nuevo debate", self.r.events()[-1]["text"])
        self.assertEqual(0, self.r.d["count"])
        self.r.limits(8, 60, 100, 800)
        for text in ("@Alpha mejora esto", "No mejores esto", "¿Qué mejora se hizo?"):
            self.sv.send(self.r, text)
            self.assertNotIn("consult", self.r.d["job"])
            self.receipt("Respuesta")
            self.sv.tick(self.r)
        self.sv.send(self.r, "Revisa el código y propón una mejora")
        self.assertIn("consult", self.r.d["job"])
        self.sv.stop(self.r)
        self.assertFalse(self.sv.tick(self.r))
        self.assertFalse(self.r.d["queue"])
        self.assertFalse(self.r.d.get("draft"))

    def test_consultation_other_languages_and_ignored_data(self):
        from dotchat.consult import inspect, requested
        self.assertTrue(requested("Dekaz, analiza este proyecto, elige el equipo adecuado y prepara la primera mejora"))
        self.assertTrue(requested("¿Puedes mejorar este proyecto?"))
        repo = Path(self.r.root)
        git(repo, "rm", "api.py")
        (repo / "keys.secret.py").write_text("def key(arg=[]): pass\n")
        (repo / "big.py").write_text("def big(arg=[]): pass\n" + " " * 65000)
        (repo / "app.ts").write_text("export function hello() {} // TODO\n")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "Web")
        report = inspect(repo, git(repo, "rev-parse", "HEAD"))
        self.assertEqual(("app.ts", 1, "TypeScript"), (report["path"], report["count"], report["language"]))
        self.assertTrue(report["editable"])
        git(repo, "rm", "app.ts")
        (repo / "scene.gd").write_text("extends Node # TODO\n")
        git(repo, "add", "scene.gd")
        git(repo, "commit", "-qm", "Godot")
        self.assertFalse(inspect(repo, git(repo, "rev-parse", "HEAD"))["editable"])
        git(repo, "rm", "scene.gd")
        git(repo, "commit", "-qm", "Solo datos excluidos")
        with self.assertRaisesRegex(ValueError, "No hay código"):
            inspect(repo, git(repo, "rev-parse", "HEAD"))

    def test_consultation_changed_target_stops_before_review(self):
        self.sv.send(self.r, "Busca una mejora")
        git(Path(self.r.root), "commit", "--allow-empty", "-qm", "Cambio")
        self.receipt("Revisa el código")
        self.sv.tick(self.r)
        self.assertIn("versión", self.r.events()[-1]["text"])
        self.assertEqual(1, self.r.d["count"])
        self.assertFalse(self.r.d["queue"])
        self.assertFalse(self.r.d.get("draft"))

    def test_delivery_review_and_integration(self):
        grant = self.db.set_github_push_grant(self.r.d["common"], repo="sol/demo", login="sol")
        self.start()
        guest = self.db.member("Guest", "backend", "bridge", "A", "Test", "Debate")
        self.r.attach(guest)
        self.propose("def quantity(n):\n    if n < 0: raise ValueError\n    return n\n")
        self.assertEqual(self.r.d["job"]["mid"], self.a)
        self.reset()
        outcome = self.r.apply()
        self.assertEqual(outcome["task"]["phase"], "verify")
        sha = outcome["task"]["head"]
        repo = Path(self.r.root)
        self.assertNotEqual(git(repo, "rev-parse", "HEAD"), sha)
        self.assertEqual(git(repo, "status", "--porcelain"), "")
        self.review("approve", "0"*40)
        self.assertEqual(self.r.d["job"]["state"], "error")
        discard(self.r)
        self.review("approve")
        self.r.apply()
        with self.assertRaises(ValueError):
            self.r.coordinate()
        self.assertFalse(self.r.d.get("github_deliveries"))
        git(repo, "merge", "--ff-only", self.r.d["work"]["ref"])
        work_before_close = dict(self.r.d["work"])
        self.r.coordinate()
        self.assertEqual(dispatch(repo, "validate")["last_closure"]["approved"], sha)
        self.assertFalse(self.r.d["work"])
        self.assertEqual([(d["sha"], d["writers"], d["grant"]) for d in self.r.d["github_deliveries"]],
                         [(sha, ["Alpha"], grant)])
        # A close from another client leaves the desktop with this old record.
        self.r.d["work"] = work_before_close
        self.r.save()
        self.reset()
        self.assertIsNone(self.r.status()["task"])
        self.assertIsNone(self.r.d["work"])
        self.assertEqual(self.r.events()[-1]["revision"], sha)

    def test_frozen_participants_and_candidate_recovery(self):
        self.start()
        versions = {mid: m["version"] for mid, m in self.db.members.items()}
        with self.assertRaises(ValueError):
            self.db.update_member(self.b)
        with self.assertRaises(ValueError):
            self.db.apply_provider_to_all("openai", "auto")
        self.assertEqual(versions, {mid: m["version"] for mid, m in self.db.members.items()})
        self.propose("def quantity(n):\n    return n + 1\n")
        with patch("dotchat.gitops.publish", side_effect=ValueError("interrupted")):
            with self.assertRaisesRegex(ValueError, "interrupted"):
                self.r.apply()
        tip = self.r.d["job"]["candidate"][0]
        before = self.r.last_human()
        with self.assertRaisesRegex(ValueError, "Recupera"):
            self.sv.send(self.r, "para")
        self.assertEqual(self.r.last_human(), before)
        self.reset()
        self.assertEqual(self.r.apply()["task"]["head"], tip)

    def test_prevent_publishing_previously_rejected_tree_on_adjustment(self):
        from dotchat import automation
        from dotchat.gitops import git as repo_git
        self.start()
        original = "def quantity(n):\n    return n + 1\n"
        self.propose(original)
        self.r.apply()
        self.review("reject")
        self.r.apply()
        self.propose("def quantity(n):\n    return n + 2\n")
        self.r.apply()
        self.review("approve")
        accepted = self.r.apply()["task"]["head"]
        automation.changes(self.r, accepted, "Mantener el comportamiento anterior para enteros")
        self.r.d["work"]["auto"] = False
        self.propose(original)
        with self.assertRaisesRegex(ValueError, "rechazado"):
            self.r.apply()
        self.assertNotIn("candidate", self.r.d["job"])
        self.assertEqual(repo_git(self.r.root, "rev-parse", self.r.d["work"]["ref"]), accepted)
        discard(self.r)
        self.assertIsNone(self.r.d["job"])

    def test_two_rejections_and_same_reviewer(self):
        self.start()
        for i in (1, 2):
            self.propose(f"def quantity(n):\n    return n + {i}\n")
            self.r.apply()
            self.review("reject")
            self.assertEqual(self.r.d["job"]["mid"], self.b)
            self.r.apply()
        self.assertTrue(self.r.status()["paused"])
        self.assertFalse(self.r.d["work"]["auto"])
        self.assertIn("Dos rechazos", self.r.d["work"]["review_stop"])
        notice = self.r.events()[-1]["text"]
        for cycle in (1, 2):
            self.assertIn(f"Revisión {cycle} ·", notice)
        self.reset()
        with self.assertRaises(ValueError):
            self.sv.resume(self.r, confirmed=True)
        self.assertEqual(sum(e["text"] == notice for e in self.r.events()), 1)
        with self.assertRaises(ValueError):
            self.sv.begin(self.r, self.a)
        from dotchat import automation
        from dotchat.webapp import ChatBackend
        from dotchat.gitops import git as repo_git
        info = ChatBackend(self.db).serialize_room(self.r)["automation"]
        self.assertTrue(info["can_withdraw"])
        self.assertFalse(info["can_resume"])
        ref = self.r.d["work"]["ref"]
        result = automation.withdraw(self.r, info["sha"], "Cancelar el encargo", True)
        self.assertIsNone(result["task"])
        self.assertEqual(result["withdrawn"], 1)
        self.assertEqual(repo_git(self.r.root, "rev-parse", ref), info["sha"])
        self.assertFalse(self.r.d["blocked"])
        self.r.start("Validar límites", ["Conservar valores positivos"], ["backend"], "api.py",
                     {"backend": self.a, "review": self.b})
        self.assertEqual(self.r.status()["task"]["title"], "Validar límites")

    def test_stop_and_limits(self):
        self.r.limits(1, 100, 200, 200)
        self.sv.send(self.r, "@Alpha @Beta consulta")
        proc = subprocess.Popen([sys.executable, "-I", "-c", "import time;time.sleep(60)"])
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.sv.processes[self.r.id] = proc
        self.sv.stop(self.r)
        self.assertIsNotNone(proc.poll())
        self.assertFalse(self.r.d["queue"])
        with self.assertRaises(ValueError):
            self.sv.resume(self.r)
        self.sv.resume(self.r, confirmed=True)
        with self.assertRaises(ValueError):
            self.sv.begin(self.r, self.b)
        self.assertEqual(self.r.d["count"], 1)

    def test_round_can_be_expanded_with_work_waiting_between_turns(self):
        self.start()
        before = self.r.status()
        previous = self.r.d["limits"].copy()
        with self.assertRaises(ValueError):
            self.r.limits(previous["calls"] - 1, previous["seconds"], previous["output"], previous["total"])
        self.r.limits(30, previous["seconds"], previous["output"], 60000)
        self.assertEqual(self.r.d["limits"]["calls"], 30)
        self.assertEqual(self.r.status()["limits"], before["limits"])
        self.assertEqual(self.r.status()["state_commit"], before["state_commit"])

    def test_stale_proposal_and_pause(self):
        self.start()
        self.propose("x = 1\n")
        self.r.human("Espera, una aclaración")
        with self.assertRaises(ValueError):
            self.r.apply()
        self.sv.stop(self.r)
        self.assertTrue(self.r.status()["paused"])
        self.sv.resume(self.r, True)
        self.assertFalse(self.r.status()["running"])
        self.assertFalse(git(Path(self.r.root), "branch", "--list", "chat/*"))

    def test_lost_claim_recovers_original_secret(self):
        self.start()
        def lost(*args, **kwargs):
            dispatch(*args, **kwargs)
            raise OSError("Respuesta perdida")
        with patch("dotchat.store.dispatch", side_effect=lambda *a, **k: lost(*a, **k)
                   if a[1] == "step" else dispatch(*a, **k)):
            with self.assertRaises(OSError):
                self.r.claim()
        self.reset()
        self.assertTrue(self.r.replay()["duplicate"])
        token = self.r.d["work"]["turn"]["secret"]
        self.assertNotIn(token, json.dumps(self.r.events()))
        self.assertNotIn(token, git(Path(self.r.root), "show", "team-state:.team/state.json"))
        self.r.finish("Interrupción recuperada", action="fail")
        self.assertFalse(self.r.status()["running"])

    def test_path_and_identity(self):
        for path in ("../api.py", ".git/config", "x:api.py", "a/../api.py", "/api.py"):
            with self.assertRaises(ValueError):
                source(self.r.root, "HEAD", path)
        with self.assertRaises(ValueError):
            self.r.start("Cambio", ["ok"], ["backend"], "api.py", {"backend": self.a, "review": self.a})
        with self.assertRaises(ValueError):
            self.r.human("sk-"+"a"*24)
        with self.assertRaises(ValueError):
            StoreDB(self.db.home)

    def test_unconfirmed_call_does_not_relaunch(self):
        self.sv.begin(self.r, self.a)
        self.reset()
        self.assertTrue(self.r.d["blocked"])
        self.assertFalse(self.sv.tick(self.r))
        with self.assertRaises(ValueError):
            self.sv.begin(self.r, self.b)
        self.sv.resume(self.r, True)
        self.assertEqual(self.r.d["count"], 1)

    def test_agent_to_agent_handoff_team_mention_and_file_attachment(self):
        self.db.set_prefs(auto_handoff=True, max_hops=2)
        msg_id = self.sv.send(self.r, "Revisad #api.py por favor")
        job1 = self.r.d["job"]
        parsed1 = json.loads(job1["prompt"])
        self.assertEqual(parsed1["attachments"][0]["path"], "api.py")
        self.assertIn("quantity", parsed1["attachments"][0]["content"])
        self.assertEqual(len(parsed1["team"]), 2)
        # Alpha mentions @Beta autonomously -> automatic handoff queued
        self.receipt("Veo que falta validar negativos. @Beta ¿qué opinas de lanzar ValueError?")
        self.sv.tick(self.r)
        job2 = self.r.d["job"]
        self.assertIsNotNone(job2)
        self.assertEqual(job2["mid"], self.b)
        self.assertEqual(job2["hop"], 1)
        # Beta mentions @Alpha back (hop 2 allowed)
        self.receipt("De acuerdo @Alpha, añade también una prueba con cero.")
        self.sv.tick(self.r)
        job3 = self.r.d["job"]
        self.assertEqual((job3["mid"], job3["hop"]), (self.a, 2))
        # Hop 2 reaches max_hops=2 -> further @Beta mention must NOT loop infinitely
        self.receipt("Perfecto @Beta, listo para preparar mejora.")
        self.sv.tick(self.r)
        self.assertIsNone(self.r.d["job"])
        self.assertEqual(self.r.d["queue"], [])
        # @equipo triggers all members in order
        self.sv.send(self.r, "@equipo resumen final")
        self.assertEqual(self.r.d["job"]["mid"], self.a)
        self.assertEqual([x["mid"] for x in self.r.d["queue"]], [self.b])
        self.receipt("Resumen Alpha")
        self.sv.tick(self.r)
        self.receipt("Resumen Beta")
        self.sv.tick(self.r)
        self.assertIsNone(self.r.d["job"])

    def test_dpapi_vault_per_agent_api_override_and_free_fallback(self):
        from dotchat.providers import build_messages, resolve_free_candidates

        self.db.set_api_key("openrouter", "or-test-secret-123456")
        self.db.set_api_key("deepseek", "ds-paid-secret-987654")
        key, _, src = self.db.get_api_key("openrouter")
        self.assertEqual((key, src), ("or-test-secret-123456", "vault"))
        conns = {c["id"]: c for c in self.db.list_connections()}
        self.assertTrue(conns["openrouter"]["configured"])
        self.assertTrue(conns["free"]["configured"])
        self.assertNotIn("or-test-secret-123456", json.dumps(conns))

        # Per-agent API update (new agents respect default_provider='openai' and fall back to 'free' under 'auto')
        c_mid = self.db.member("Sofia", "frontend")
        self.assertEqual(self.db.members[c_mid]["provider"], "openai")
        self.db.set_prefs(default_provider="auto")
        c_free_mid = self.db.member("Nico", "docs")
        self.assertEqual(self.db.members[c_free_mid]["provider"], "free")
        self.db.update_member(self.b, provider="deepseek", model="deepseek-chat", avatar="🔍")
        self.assertEqual(self.db.members[self.b]["provider"], "deepseek")

        env = self.db.build_provider_env({"provider": "free", "alias": "DEFAULT"})
        self.assertEqual(env["OPENROUTER_API_KEY"], "or-test-secret-123456")
        with patch.dict(os.environ, env, clear=False):
            cands = resolve_free_candidates("auto")
            self.assertEqual(cands[0][0], "openrouter")
            self.assertEqual(cands[0][3], "openrouter/free")

        # Multi-turn message formatting check
        sys_m, turns = build_messages({
            "prompt": json.dumps({
                "project": "Demo",
                "agent": "Sofia",
                "profile": "frontend",
                "instructions": "Cuida la UI",
                "team": [{"name": "Sofia", "profile": "frontend"}, {"name": "Brais", "profile": "review"}],
                "conversation": [
                    {"id": 1, "author": "Tú", "text": "Hola equipo"},
                    {"id": 2, "author": "Sofia", "text": "¡Hola!"},
                    {"id": 3, "author": "Brais", "text": "Revisemos el diseño"},
                ],
            })
        })
        self.assertIn("@Brais", sys_m[0]["content"])
        self.assertEqual([t["role"] for t in turns], ["user", "assistant", "user"])

    def test_auto_onboard_git_repo_fenced_json_and_webapp_api(self):
        from io import BytesIO
        from dotchat.webapp import ChatBackend, make_handler
        from dotchat.web_assets import render_html

        plain = self.home / "plain_project"
        plain.mkdir()
        (plain / "index.html").write_text("<h1>Hola</h1>\n", encoding="utf-8")
        (plain / "app.py").write_text("def greet():\n    return 'hola'\n", encoding="utf-8")

        with self.assertRaises(ValueError):
            self.db.register_or_adopt(plain, project_name="App Pastel", attach_starter_team=True)
        self.assertFalse((plain / ".git").exists())
        git(plain, "init", "-b", "main")
        git(plain, "add", "app.py", "index.html")
        git(plain, "commit", "-m", "Versión inicial")
        room = self.db.register_or_adopt(plain, project_name="App Pastel", attach_starter_team=True)
        self.assertEqual(room.d["name"], "App Pastel")
        self.assertGreaterEqual(len(room.d["members"]), 2)
        self.assertTrue(all(self.db.members[m]["provider"] == "openai" for m in room.d["members"]))

        # Fenced JSON + search/replace edits support in operational execute turn
        self.start()
        self.sv.begin(self.r, operational=True)
        fenced = '```json\n{"text":"Usando bloque search/replace","edits":[{"search":"return n","replace":"if n < 0: raise ValueError\\n    return n"}]}\n```'
        self.receipt(fenced)
        self.sv.tick(self.r)
        self.assertEqual(self.r.d["job"]["state"], "ready")
        self.assertIn("ValueError", self.r.d["job"]["answer"]["content"])
        self.r.apply()
        self.assertEqual(self.r.status()["task"]["phase"], "verify")

        backend = ChatBackend(self.db, initial_repo=self.r.root, auto_shutdown=False)
        handler = make_handler(backend, render_html)

        def send(request):
            output = BytesIO()

            class MemoryHandler(handler):
                def setup(self):
                    self.rfile, self.wfile = BytesIO(request), output

                def finish(self):
                    pass

            MemoryHandler(None, ("127.0.0.1", 0), None)
            return output.getvalue().split(b"\r\n\r\n", 1)

        headers = b"Host: 127.0.0.1\r\n"
        request = b"GET /api/bootstrap HTTP/1.0\r\n" + headers
        head, _ = send(request + b"\r\n")
        self.assertIn(b"403", head.splitlines()[0])
        token = b"X-DotChat-Token: " + backend.token.encode() + b"\r\n"
        head, body = send(request + token + b"\r\n")
        self.assertIn(b"200", head.splitlines()[0])
        boot = json.loads(body)
        self.assertEqual(boot["prefs"]["theme"], "pastel")
        self.assertGreaterEqual(len(boot["rooms"]), 2)
        self.assertEqual(boot["active_room"]["work"], {"path": "api.py"})
        payload = json.dumps({"room_id": self.r.id}).encode()
        request = b"POST /api/new-discussion HTTP/1.0\r\n" + headers + token
        head, body = send(request + f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
        self.assertIn(b"200", head.splitlines()[0])
        nr = json.loads(body)["room"]
        self.assertEqual((nr["usage"]["count"], nr["kit_status"]["task"]["phase"]), (0, "verify"))

    def test_exhausted_round_can_be_renewed_between_turns(self):
        self.start()
        before = self.r.status()
        self.r.d["count"] = self.r.d["limits"]["calls"]
        tools_used = self.r.d["tools"]
        with self.assertRaisesRegex(ValueError, "Nuevo debate"):
            self.sv.begin(self.r, operational=True)
        self.r.new_discussion()
        self.assertEqual(self.r.d["count"], 0)
        self.assertEqual(self.r.d["tools"], tools_used)
        self.assertEqual(self.r.status()["state_commit"], before["state_commit"])
        self.sv.begin(self.r, operational=True)
        with self.assertRaises(ValueError):
            self.r.new_discussion()

    def test_provider_quota_keeps_advice_and_skips_failed_connection(self):
        from dotchat.providers import diagnosis, request, resolve_free_candidates, test_provider_ping

        env = {"OPENROUTER_API_KEY": "test-key", "GEMINI_API_KEY": "test-gemini", "GROQ_API_KEY": "test-groq"}
        quota = urllib.error.HTTPError("private", 429, "private", {"Retry-After": "60"}, None)
        job = dict(provider="free", model="vendor/paid", prompt="test", run="run", max_tokens=300)
        with patch("dotchat.providers.detect_ollama_models", return_value=["local-test"]), \
             patch("dotchat.providers._call_openai_compat", side_effect=[quota, urllib.error.URLError("private")]) as call:
            candidates = resolve_free_candidates(job["model"], env)
            self.assertEqual({row[0] for row in candidates}, {"openrouter", "ollama"})
            self.assertTrue(all(m.endswith(":free") or m == "openrouter/free" for p, _, _, m in candidates if p == "openrouter"))
            with self.assertRaisesRegex(ValueError, "openrouter.*429.*60 s") as failure:
                request(job, env)
            self.assertEqual([c.args[7] for c in call.call_args_list], ["openrouter", "ollama"])
            self.assertNotIn("private", diagnosis(failure.exception))
            call.reset_mock(side_effect=True)
            call.side_effect = [quota, {"text": "OK", "resolved_provider": "ollama"}]
            self.assertEqual(request(job, env)["resolved_provider"], "ollama")
        before = dict(os.environ)
        with patch("dotchat.providers.request", return_value={"text": "OK"}) as send:
            self.assertTrue(test_provider_ping("gemini", "test-other-key")["ok"])
            self.assertEqual(send.call_args.args[1]["GEMINI_API_KEY"], "test-other-key")
        self.assertEqual(dict(os.environ), before)

    def test_stream_quota_is_not_saved_as_partial_success(self):
        import io
        from dotchat.providers import _call_openai_compat

        stream = io.BytesIO(
            b'data: {"choices":[{"delta":{"content":"partial"}}]}\n'
            b'data: {"error":{"status":"RESOURCE_EXHAUSTED","message":"private"}}\n'
        )
        stream.headers = {"Content-Type": "text/event-stream"}
        with patch("dotchat.providers._client") as client:
            client.return_value.open.return_value = stream
            with self.assertRaisesRegex(ValueError, "gemini.*429.*Cuota") as failure:
                _call_openai_compat("https://example.invalid", "fake", "test", [], [], 300, "run",
                                    "gemini", self.home / "fake.stream")
            self.assertNotIn("private", str(failure.exception))

    def test_smart_openai_router_token_pruning_and_monthly_budget(self):
        from dotchat.router import select_route, estimate_cost_usd
        from dotchat.providers import _build_chat_payload

        # 1. Casual short chat uses Luna with a short history.
        r_light = select_route(provider="openai", requested_model="auto", profile="product", user_text="Hola equipo, ¿qué tal?")
        self.assertEqual((r_light["tier"], r_light["primary_model"], r_light["reasoning_effort"]), ("nano", "gpt-6-luna", "minimal"))
        self.assertLessEqual(r_light["history_limit"], 6)

        # 2. Implementation questions use Sol.
        r_code = select_route(provider="openai", requested_model="auto", profile="backend", user_text="Implementa validación en api.py", has_attachments=True)
        self.assertEqual((r_code["tier"], r_code["primary_model"], r_code["reasoning_effort"]), ("mini", "gpt-6.2-sol", "low"))

        # 3. Deep QA uses Astra.
        r_audit = select_route(provider="openai", requested_model="auto", profile="review", user_text="Haz una auditoría de seguridad y concurrencia")
        self.assertEqual((r_audit["tier"], r_audit["primary_model"]), ("reasoning", "gpt-6.2-astra"))

        # 4. A rejected implementation gets a stronger model on its correction.
        r_exec = select_route(provider="openai", requested_model="auto", profile="backend", phase="execute", rejections=1)
        self.assertEqual((r_exec["tier"], r_exec["primary_model"]), ("flagship", "gpt-6.2-astra"))

        # 5. OpenAI payload compatibility (max_completion_tokens vs max_tokens)
        p_gpt5 = _build_chat_payload("openai", "gpt-5-mini", [{"role": "user", "content": "hi"}], 600, stream=True, reasoning_effort="minimal")
        self.assertIn("max_completion_tokens", p_gpt5)
        self.assertEqual(p_gpt5["max_completion_tokens"], 600)
        self.assertNotIn("max_tokens", p_gpt5)
        self.assertEqual(p_gpt5["reasoning_effort"], "minimal")
        p_o4 = _build_chat_payload("openai", "o4-mini", [{"role": "user", "content": "hi"}], 1400, stream=False, reasoning_effort="minimal")
        self.assertEqual(p_o4["reasoning_effort"], "low")

        # 6. Estimated spending ledger and the shared OpenAI configuration
        self.db.set_api_key("openai", "sk-proj-test1234567890")
        self.assertEqual(self.db.preferred_agent_provider(), "openai")
        self.db.set_prefs(default_provider="free")
        self.assertEqual(self.db.preferred_agent_provider(), "free")
        self.db.set_prefs(default_provider="openai")
        self.assertEqual(self.db.preferred_agent_provider(), "openai")
        c1 = self.db.member("Iria", "backend", "free", "DEFAULT", "auto", "Backend")
        changed = self.db.apply_provider_to_all("openai", "auto")
        self.assertGreaterEqual(changed, 1)
        self.assertEqual(self.db.members[c1]["provider"], "openai")

        cost = estimate_cost_usd("gpt-5-mini", prompt_tokens=4000, completion_tokens=500, cached_tokens=2000)
        self.assertGreater(cost, 0.0)
        self.assertLess(cost, 0.01)
        for month in ("spend:2026-11", "spend:2026-12"):
            with patch.object(self.db, "_month_key", return_value=month):
                self.db.record_spend(cost_usd=cost, tokens=4500, cached_tokens=2000, model="gpt-5-mini")
        summary = self.db.get_budget_summary()
        self.assertNotIn("budget_usd", summary)
        self.assertAlmostEqual(summary["spent_usd"], round(cost * 2, 4))
        self.assertEqual(summary["cached_tokens"], 4000)
