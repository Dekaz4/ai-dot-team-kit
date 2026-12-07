"""Pruebas del ciclo con un grafo de commits real y sin tocar repositorios del usuario."""
from copy import deepcopy
from pathlib import Path
import secrets
import os
from unittest.mock import patch
import subprocess
import tempfile
import unittest

from dotkit import engine
from dotkit.config import make_config
from dotkit.proof import Proof
from dotkit.selection import CATALOG


class Cycle(unittest.TestCase):
    @classmethod
    def git(cls, *args, data=None):
        return subprocess.run(
            ["git", "-C", str(cls.repo), "-c", "user.name=Test", "-c",
             "user.email=test@localhost", "-c", "commit.gpgsign=false", *args],
            input=data, capture_output=True, check=True,
        ).stdout.decode().strip()

    @classmethod
    def commit(cls, content, parent=None, label="cambio"):
        blob = cls.git("hash-object", "-w", "--stdin", data=content.encode())
        tree = cls.git("mktree", data=f"100644 blob {blob}\tapi.py\n".encode())
        parents = ["-p", parent] if parent else []
        return cls.git("commit-tree", tree, *parents, "-m", label)

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="dotkit flow ")
        cls.addClassCleanup(temp.cleanup)
        cls.repo = Path(temp.name)
        cls.git("init", "--bare", "-q", "-b", "main")
        cls.base = cls.commit("v0")
        cls.first = cls.commit("v1", cls.base)
        cls.second = cls.commit("v2", cls.first)
        cls.other = cls.commit("v1", cls.base, "mismo contenido, otra rama")
        cls.unchanged = cls.commit("v1", cls.first, "solo metadatos")
        cls.reverted = cls.commit("v0", cls.first)
        cls.proof = Proof(cls.repo, None, "main")

    def setUp(self):
        self.integrate(self.base)
        self.now = 1000
        self.seq = 0
        self.s = self.project()

    def project(self, name="Facturación", **limits):
        brief = dict(project=name, objective="Corregir el cálculo de cuotas",
                     evidence=["api.py contiene el cálculo"], constraints=["Sin dependencias"],
                     tools=["Python"], risk="medium", complexity="low", budget=7,
                     needs=["backend", "performance"], task_needs=["backend"],
                     target="main", commit=self.base, limits=limits)
        config, _ = make_config(brief, {"commit": self.base})
        return engine.create(config, None)

    def integrate(self, sha):
        self.git("update-ref", "refs/heads/main", sha)

    @property
    def active(self):
        return self.s["active"]

    def apply(self, cmd, **request):
        proposed = deepcopy(self.s)
        engine.transition(proposed, cmd, request, self.now, self.proof)
        engine.validate(proposed)
        self.s = proposed
        self.now += 1

    def start(self, tid="cambio-1", needs=None):
        self.apply("start", task=dict(id=tid, title="Corregir redondeo",
                                     criteria=["El total conserva dos decimales"],
                                     needs=needs or ["backend"]))

    def claim(self, actor="ana", **fields):
        self.seq += 1
        secret = secrets.token_hex(32)
        r = dict(action="claim", actor=actor, task=self.active["id"], secret=secret,
                 phase=self.active["phase"], profile=self.active["owner"], run=f"turno-{self.seq}")
        self.apply("step", **(r | fields))
        self.token = secret
        return self.active["claim"]

    def finish(self, action="finish", **fields):
        claim = self.active["claim"]
        request = dict(action=action, task=self.active["id"], run=claim["run"],
                       token=self.token, evidence="Caso de prueba ejecutado")
        self.apply("step", **(request | fields))

    def define(self):
        self.claim("coordinacion")
        self.finish()

    def implement(self, sha, actor="dev"):
        self.claim(actor)
        self.finish(sha=sha)

    def review(self, sha, decision="approve"):
        self.claim("auditora")
        self.finish(sha=sha, decision=decision)

    def pending_review(self):
        self.start()
        self.define()
        self.implement(self.first)

    def test_approval_is_not_integration_and_matching_tree_is_not_ancestry(self):
        self.pending_review()
        self.review(self.first)
        self.claim("cierre")
        for unmerged in (self.base, self.other, self.second):
            self.integrate(unmerged)
            with self.assertRaises(ValueError):
                self.finish()
            self.assertFalse(self.s["history"])
        self.integrate(self.unchanged)
        self.finish()
        self.assertIsNone(self.active)
        item, = self.s["history"]
        self.assertEqual(item["closure"]["approved"], self.first)
        self.assertEqual(item["closure"]["integrated"], self.unchanged)
        self.assertEqual(item["definition"]["actor"], "coordinacion")
        self.assertEqual(item["deliveries"][0]["actor"], "dev")
        self.assertEqual(item["approval"]["actor"], "auditora")
        with self.assertRaises(ValueError):
            self.start()
        self.start("cambio-2", ["performance"])
        self.assertEqual(self.active["plan"]["execute"], ["performance"])
        self.assertNotIn("backend", engine.task_profiles(self.active["plan"]))

    def test_project_task_and_running_turns_are_distinct(self):
        self.start()
        self.assertIn("performance", self.s["config"]["profiles"])
        self.assertNotIn("performance", engine.task_profiles(self.active["plan"]))
        self.assertIsNone(self.active["claim"])
        with self.assertRaises(ValueError):
            self.start("otra")
        with self.assertRaises(ValueError):
            self.claim(profile="performance")
        with self.assertRaises(ValueError):
            self.claim(phase="close")
        c = self.claim()
        with self.assertRaises(ValueError):
            self.claim("otro")
        self.assertEqual(self.active["claim"], c)
        self.assertEqual(len(self.active["runs"]), 1)
        with self.assertRaises(ValueError):
            self.finish(token="inventado")
        self.finish()
        with self.assertRaises(ValueError):
            self.claim(run=c["run"])

    def test_two_sequential_specialists_have_a_single_writer(self):
        self.start(needs=["backend", "performance"])
        self.define()
        first, second = self.active["plan"]["execute"]
        self.assertEqual(self.active["owner"], first)
        with self.assertRaises(ValueError):
            self.claim(profile=second)
        self.implement(self.first, first)
        self.assertEqual(self.active["phase"], "execute")
        self.assertEqual(self.active["owner"], second)
        self.implement(self.second, second)
        self.assertEqual(self.active["phase"], "verify")
        self.assertEqual([x["profile"] for x in self.active["deliveries"]], [first, second])
        for author in (first, second):
            with self.assertRaises(ValueError):
                self.claim(author)

    def test_reviewer_can_request_only_one_specialist_for_a_fix(self):
        self.start(needs=["backend", "performance"])
        self.define()
        self.implement(self.first, "dev")
        self.implement(self.second, "medicion")
        with self.assertRaises(ValueError):
            self.claim("DEV")
        self.claim("auditora")
        with self.assertRaises(ValueError):
            self.finish(sha=self.second, decision="reject", fixes=["graphics"])
        self.finish(sha=self.second, decision="reject", fixes=["backend"])
        self.assertEqual(self.active["writers"], ["backend"])
        third = self.commit("v3", self.second)
        self.implement(third, "dev")
        self.assertEqual(self.active["phase"], "verify")
        self.review(third)
        self.assertEqual(self.active["phase"], "close")

    def test_rejection_freezes_reviewer_and_requires_new_content(self):
        self.pending_review()
        with self.assertRaises(ValueError):
            self.claim("dev")
        self.claim("auditora")
        with self.assertRaises(ValueError):
            self.finish(sha=self.second, decision="approve")
        self.finish(sha=self.first, decision="reject")
        self.assertIsNone(self.active["approval"])
        self.assertEqual(self.active["cycle"], 2)
        with self.assertRaises(ValueError):
            self.claim("auditora")
        self.claim("dev")
        for value in (self.first, self.unchanged, self.other, self.reverted, "HEAD", self.second[:7]):
            with self.assertRaises(ValueError):
                self.finish(sha=value)
        self.finish(sha=self.second)
        with self.assertRaises(ValueError):
            self.claim("otra-auditora")
        self.review(self.second)
        self.assertEqual(self.active["approval"]["sha"], self.second)
        self.assertEqual(len(self.active["reviews"]), 2)

    def test_changed_target_requires_another_independent_review(self):
        self.pending_review()
        self.review(self.first)
        self.integrate(self.second)
        self.apply("reconcile", task=self.active["id"], revalidate=True)
        self.assertEqual(self.active["phase"], "verify")
        self.assertIsNone(self.active["approval"])
        with self.assertRaises(ValueError):
            self.claim("otro")
        self.review(self.second)
        self.claim()
        self.finish()
        self.assertEqual(self.s["history"][0]["closure"]["integrated"], self.second)

    def test_reverted_delivery_cannot_be_revalidated_or_closed(self):
        self.pending_review()
        self.review(self.first)
        self.integrate(self.reverted)
        with self.assertRaises(ValueError):
            self.apply("reconcile", task=self.active["id"], revalidate=True)
        self.assertEqual(self.active["head"], self.first)
        self.claim()
        with self.assertRaises(ValueError):
            self.finish()
        self.assertFalse(self.s["history"])

    def test_revalidation_cannot_exceed_cycle_cap(self):
        self.s = self.project(max_cycles=1)
        self.pending_review()
        self.review(self.first)
        self.integrate(self.second)
        self.apply("reconcile", task=self.active["id"], revalidate=True)
        self.assertEqual(self.s["paused"]["kind"], "cycles")
        self.assertIsNone(self.active["approval"])
        with self.assertRaises(ValueError):
            self.claim()

    def test_custom_profiles_can_complete_every_phase(self):
        brief = deepcopy(self.s["config"]["brief"])
        brief.update(target="main", commit=self.base, needs=["backend"],
                     catalog={"api-python": deepcopy(CATALOG["backend"]),
                              "contratos": deepcopy(CATALOG["review"])},
                     exclude=["backend", "review"])
        config, _ = make_config(brief, {"commit": self.base})
        self.s = engine.create(config, None)
        self.pending_review()
        self.assertEqual(set(config["profiles"]), {"api-python", "contratos"})
        self.assertEqual(self.active["owner"], "contratos")
        self.review(self.first)
        self.integrate(self.first)
        self.claim("integracion")
        self.finish()
        done, = self.s["history"]
        self.assertEqual(done["deliveries"][0]["profile"], "api-python")
        self.assertEqual(done["approval"]["profile"], "contratos")

    def test_pause_revokes_old_turn_while_preserving_task_and_configuration(self):
        self.start()
        original = deepcopy(self.s["config"])
        old = self.claim()
        old_token = self.token
        self.apply("pause", reason="Ventana de mantenimiento")
        self.assertIsNone(self.active["claim"])
        with self.assertRaises(ValueError):
            self.claim()
        with self.assertRaises(ValueError):
            self.apply("resume", stopped=False, reason="Sin confirmar")
        self.apply("resume", stopped=True, reason="Proceso detenido")
        self.claim()
        with self.assertRaises(ValueError):
            self.finish(run=old["run"], token=old_token)
        self.finish()
        self.assertEqual(self.s["config"], original)
        self.assertEqual(self.active["id"], "cambio-1")

    def test_expiry_does_not_automatically_reassign_a_writer(self):
        self.start()
        self.define()
        self.now = self.claim("dev")["expires"]
        with self.assertRaises(ValueError):
            self.finish(sha=self.first)
        with self.assertRaises(ValueError):
            self.claim("otro")
        self.apply("reconcile")
        self.assertEqual(self.s["paused"]["kind"], "expired")
        self.assertIsNone(self.active["claim"])
        self.apply("resume", stopped=True, reason="Se detuvo el ejecutor")
        self.implement(self.first)
        self.assertEqual(self.active["phase"], "verify")

    def test_attempts_can_be_recovered_but_total_runs_remain_bounded(self):
        self.s = self.project(max_attempts=2, max_runs=4)
        self.start()
        for _ in range(2):
            self.claim()
            self.finish("fail")
        self.assertEqual(self.s["paused"]["kind"], "attempts")
        self.apply("resume", stopped=True, reason="Se corrigió el entorno")
        self.define()
        self.implement(self.first)
        self.assertEqual(self.s["paused"]["kind"], "budget")
        with self.assertRaises(ValueError):
            self.apply("resume", stopped=True, reason="Reintentar")

    def test_cycle_cap_blocks_reopening_after_rejection(self):
        self.s = self.project(max_cycles=1)
        self.pending_review()
        self.review(self.first, "reject")
        self.assertEqual(self.s["paused"]["kind"], "cycles")
        self.assertIsNone(self.active["approval"])
        with self.assertRaises(ValueError):
            self.apply("resume", stopped=True, reason="Cambiar de revisor")
        with self.assertRaises(ValueError):
            self.start("alternativa")

    def test_projects_keep_separate_state(self):
        self.start()
        self.claim()
        first = self.s
        self.s = self.project("Segundo proyecto")
        self.start(needs=["performance"])
        self.claim()
        self.assertNotEqual(first["active"]["claim"]["token_hash"], self.active["claim"]["token_hash"])
        self.assertNotEqual(first["active"]["plan"], self.active["plan"])
        self.apply("pause", reason="Dependencia externa")
        self.assertIsNone(first["paused"])
        self.assertIsNotNone(first["active"]["claim"])

    def test_invalid_scope_and_silent_rule_changes_are_rejected(self):
        with self.assertRaises(ValueError):
            self.start(needs=["graphics"])
        self.start()
        for field, value in (("owner", "backend"), ("owner", "inventado"), ("criteria", [])):
            invalid = deepcopy(self.s)
            invalid["active"][field] = value
            with self.assertRaises(ValueError):
                engine.validate(invalid)
        invalid = deepcopy(self.s)
        invalid["config"]["limits"]["max_cycles"] += 1
        with self.assertRaises(ValueError):
            engine.validate(invalid)

    def test_cannot_replace_head_before_verification(self):
        self.pending_review()
        self.active["head"] = self.second
        with self.assertRaises(ValueError):
            engine.validate(self.s)

    def test_environment_cannot_redirect_integration(self):
        with tempfile.TemporaryDirectory() as other:
            subprocess.run(["git", "init", "-q", "-b", "main", other], check=True)
            with patch.dict(os.environ, {"GIT_DIR": str(Path(other) / ".git"), "GIT_WORK_TREE": other}):
                self.assertEqual(self.proof.target(), self.base)

    def test_future_competence_also_needs_definition_and_closure(self):
        brief = deepcopy(self.s["config"]["brief"])
        brief.update(target="main", commit=self.base, exclude=["review", "performance"],
                     catalog={"audit-backend": dict(CATALOG["review"], phases=["verify"]),
                              "perf-only": dict(CATALOG["performance"], phases=["execute"])})
        with self.assertRaisesRegex(ValueError, "define.*performance"):
            make_config(brief, {"commit": self.base})


if __name__ == "__main__":
    unittest.main()
