"""The providers here are test doubles. Git, SQLite and child processes are real."""
import json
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
from dotchat.runtime import Supervisor, spool, discard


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
