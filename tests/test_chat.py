"""The providers here are test doubles. Git, SQLite and child processes are real."""
import json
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
        original = self.sv.send(self.r, "Mejora esto")
        job = self.r.d["job"]
        self.assertEqual((self.a, original, None), (job["mid"], job["reply"], job["phase"]))
        self.assertEqual(self.r.d["count"], 1)
        self.assertIsNone(self.r.status()["task"])
        self.assertEqual(json.loads(job["prompt"])["conversation"][-1]["text"], "Mejora esto")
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
        original = self.r.human("Mejora esto")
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
        self.assertIn("presupuesto", self.r.events()[-1]["text"])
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
        first = self.sv.send(self.r, "Mejora esto")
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

    def test_delivery_review_and_integration(self):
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
        git(repo, "merge", "--ff-only", self.r.d["work"]["ref"])
        self.r.coordinate()
        self.assertEqual(dispatch(repo, "validate")["last_closure"]["approved"], sha)
        self.assertFalse(self.r.d["work"])

    def test_two_rejections_and_same_reviewer(self):
        self.start()
        for i in (1, 2):
            self.propose(f"def quantity(n):\n    return n + {i}\n")
            self.r.apply()
            self.review("reject")
            self.assertEqual(self.r.d["job"]["mid"], self.b)
            self.r.apply()
        self.assertTrue(self.r.status()["paused"])
        self.reset()
        with self.assertRaises(ValueError):
            self.sv.resume(self.r, confirmed=True)
        with self.assertRaises(ValueError):
            self.sv.begin(self.r, self.a)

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
