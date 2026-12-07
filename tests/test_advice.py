"""Temporary repositories only. All actors and assignments are fixtures."""
from copy import deepcopy
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from demo import fixture, git
from dotkit import engine
from dotkit.cli import dispatch
from dotkit.config import make_config
from dotkit.proof import Proof
from dotkit.views import render, status


class Advice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = TemporaryDirectory(prefix="dot-advice-")
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.request = fixture(cls.root)
        cls.proof = Proof(cls.root, None, "main")
        cls.base = cls.proof.target()
        cls.config, _ = make_config(cls.request["brief"], {"commit": cls.base})
        git(cls.root, "switch", "-qc", "changes")
        cls.versions = []
        for i in (1, 2, 1):
            (cls.root / "api.py").write_text(f"revision = {i}\n", encoding="utf8")
            git(cls.root, "commit", "-qam", f"revision {i}")
            cls.versions.append(git(cls.root, "rev-parse", "HEAD"))

    def setUp(self):
        self.s = engine.create(deepcopy(self.config), None)
        self.now = 1000
        self.step("start", task=self.request["task"])
        self.claim("coord")
        self.finish()

    @property
    def t(self):
        return self.s["active"]

    def step(self, command, **payload):
        new = deepcopy(self.s)
        engine.transition(new, command, payload, self.now, self.proof)
        engine.validate(new)
        self.s = new
        self.now += 1

    def claim(self, actor, **extra):
        secret = secrets.token_hex(32)
        payload = dict(action="claim", phase=self.t["phase"], profile=self.t["owner"],
                       actor=actor, task=self.t["id"], run=f"call-{self.now}", secret=secret)
        self.step("step", **(payload | extra))
        self.secret = secret

    def finish(self, action="finish", **fields):
        self.step("step", action=action, task=self.t["id"], run=self.t["claim"]["run"],
                  token=self.secret, evidence="Diagnóstico registrado", **fields)

    def consult(self, key="sqlite"):
        self.claim("asesora", advice=key, sha=self.t["head"], topic="Revisar transacciones")

    def deliver(self, i=0):
        self.claim("dev")
        self.finish(sha=self.versions[i])

    def decision(self, decision="approve"):
        self.claim("reviewer")
        self.finish(sha=self.t["head"], decision=decision)

    def change(self, **fields):
        req = dict(task=self.t["id"], sha=self.t["head"], reason="Completar la validación")
        self.step("changes", **(req | fields))

    def test_advice_cannot_write_vote_overlap_or_change_roles(self):
        self.deliver()
        original = deepcopy(self.t)
        with self.assertRaises(ValueError):
            self.claim("asesora", advice="old", sha=self.base, topic="Versión obsoleta")
        self.consult()
        self.assertIn("solo lectura", render(self.s)[".team/BOARD.md"])
        self.assertEqual(status(self.s, self.now)["running"][0]["advice"], "sqlite")
        with self.assertRaises(ValueError):
            self.claim("reviewer")
        for fields in [dict(sha=self.t["head"]), dict(decision="approve"), dict(advice="otra")]:
            with self.assertRaises(ValueError):
                self.finish(**fields)
        self.finish()
        for k in original.keys() - {"runs"}:
            self.assertEqual(original[k], self.t[k], k)
        self.assertIn("Diagnóstico registrado", render(self.s)[".team/BOARD.md"])
        with self.assertRaises(ValueError):
            self.consult()
        with self.assertRaisesRegex(ValueError, "asesor"):
            self.claim("ASESORA")
        self.decision("reject")
        self.consult("revision")
        self.finish()
        self.assertEqual(self.t["reviewer"], "reviewer")
        self.deliver(1)
        with self.assertRaises(ValueError):
            self.claim("asesora")
        self.decision()
        self.assertEqual(self.t["phase"], "close")

    def test_advice_expiry_recovers_original_turn_and_counts_runs(self):
        self.consult()
        self.now = self.t["claim"]["expires"]
        with self.assertRaises(ValueError):
            self.finish()
        self.step("reconcile")
        self.assertEqual(self.s["paused"]["kind"], "expired")
        self.step("resume", stopped=True, reason="Proceso asesor detenido")
        self.assertEqual(self.t["runs"][-1]["outcome"], "interrupted")
        self.assertEqual(self.t["attempts"], 0)
        with self.assertRaisesRegex(ValueError, "asesor"):
            self.claim("asesora")
        self.deliver()
        self.assertEqual(len(self.t["runs"]), 3)

    def test_advice_cannot_spend_required_turns(self):
        limits = self.s["config"]["limits"]
        limits["max_runs"] = 4
        self.t["frozen"] = engine.freeze(self.s["config"], self.t)
        with self.assertRaisesRegex(ValueError, "turnos"):
            self.consult()

    def test_request_adjustments_requires_same_version_and_reviewer(self):
        self.deliver()
        with self.assertRaises(ValueError):
            self.change()
        self.decision()
        with self.assertRaises(ValueError):
            self.change(sha=self.base)
        self.change()
        self.assertEqual(self.t["phase"], "execute")
        self.assertIsNone(self.t["approval"])
        self.assertEqual(self.t["cycle"], 2)
        self.assertEqual(status(self.s, self.now)["task"]["last_change"]["sha"], self.versions[0])
        self.claim("dev")
        with self.assertRaises(ValueError):
            self.finish(sha=self.versions[0])
        self.finish(sha=self.versions[1])
        with self.assertRaises(ValueError):
            self.claim("replacement")
        self.decision()
        self.change()
        self.claim("dev")
        with self.assertRaisesRegex(ValueError, "ajustes"):
            self.finish(sha=self.versions[2])
        self.assertEqual(len(self.t["reviews"]), 2)

    def test_user_can_archive_before_first_delivery_without_resetting_assignment(self):
        request = dict(task=self.t["id"], sha=self.base, reason="Falta una dependencia", stopped=True)
        with self.assertRaises(ValueError):
            self.step("withdraw", **request)
        self.step("pause", reason="Cancelación solicitada")
        self.step("withdraw", **request)
        self.assertIsNone(self.t)
        self.assertFalse(self.s["history"])
        self.assertEqual(status(self.s, self.now)["withdrawn"], 1)
        self.assertIn("sin integración", render(self.s)[".team/BACKLOG.md"])
        for tid in ("PED-1", "otra"):
            with self.assertRaises(ValueError):
                self.step("start", task=self.request["task"] | {"id": tid})

    def test_archive_keeps_rejection_after_provider_failure(self):
        self.deliver()
        self.decision("reject")
        self.claim("dev")
        self.finish("fail")
        self.step("pause", reason="Incidencia del proveedor")
        reviews = deepcopy(self.t["reviews"])
        self.step("withdraw", task=self.t["id"], sha=self.t["head"], stopped=True, reason="Detener el encargo")
        self.assertEqual(self.s["withdrawn"][-1]["reviewer"], "reviewer")
        self.assertEqual(self.s["withdrawn"][-1]["reviews"], reviews)
        with self.assertRaises(ValueError):
            self.step("start", task=self.request["task"] | {"id": "otra"})

    def test_archive_keeps_approval_only_before_integration(self):
        self.deliver()
        self.decision()
        original = deepcopy(self.t)
        self.step("pause", reason="Decisión del usuario")
        self.step("withdraw", task=original["id"], sha=original["head"], stopped=True, reason="Cambió la prioridad")
        self.assertEqual(self.s["withdrawn"][-1]["approval"], original["approval"])
        self.assertFalse(self.s["history"])

    def test_archive_after_two_rejections_preserves_scope_reviews_and_trees(self):
        self.deliver()
        self.decision("reject")
        self.deliver(1)
        self.decision("reject")
        self.step("pause", reason="Dos rechazos")
        self.assertTrue(engine.can_withdraw(self.s))
        with self.assertRaisesRegex(ValueError, "Dos rechazos"):
            self.step("resume", stopped=True, reason="Repetir la corrección")
        original = deepcopy(self.t)
        request = dict(task=original["id"], sha=original["head"], reason="El operador archiva", stopped=True)
        for invalid in ({"stopped": False}, {"sha": self.versions[0]}, {"task": "otra"}):
            with self.assertRaises(ValueError):
                self.step("withdraw", **(request | invalid))
        self.step("withdraw", **request)
        self.assertIsNone(self.t)
        self.assertIsNone(self.s["paused"])
        self.assertFalse(self.s["history"])
        self.assertEqual(status(self.s, self.now)["withdrawn"], 1)
        archived = self.s["withdrawn"][0]
        self.assertEqual({key: archived[key] for key in original}, original)
        self.assertEqual(archived["withdrawal"]["run"], original["reviews"][-1]["run"])
        self.assertEqual(self.proof.target(), self.base)
        with self.assertRaisesRegex(ValueError, "retirado"):
            self.step("start", task=self.request["task"] | {"id": "otra", "criteria": original["criteria"][::-1]})
        self.step("start", task=self.request["task"] | {"id": "otra", "title": "Encargo distinto"})
        self.claim("coord")
        self.finish()
        self.claim("dev")
        with self.assertRaisesRegex(ValueError, "rechazado"):
            self.finish(sha=self.versions[0])

    def test_manual_archive_of_unreviewed_delivery_requires_unchanged_target(self):
        self.deliver()
        self.assertFalse(engine.can_withdraw(self.s))
        self.step("pause", reason="El usuario ha solicitado cancelar")
        self.assertTrue(engine.can_withdraw(self.s))
        request = dict(task=self.t["id"], sha=self.t["head"], reason="Cancelada por el usuario", stopped=True)
        with patch.object(self.proof, "target", return_value=self.versions[0]):
            with self.assertRaisesRegex(ValueError, "rama de destino"):
                self.step("withdraw", **request)
        self.step("withdraw", **request)
        archived = self.s["withdrawn"][0]
        self.assertEqual(archived["head"], self.versions[0])
        self.assertEqual(archived["withdrawal"]["run"], archived["deliveries"][-1]["run"])
        self.assertFalse(self.s["history"])

    def test_atomic_idempotent_consultation_in_git(self):
        with TemporaryDirectory() as folder:
            repo = Path(folder)
            req = fixture(repo)
            t = dispatch(repo, "adopt", req)["task"]
            for i in (0, 1):
                run = f"trial-{i}"
                payload = dict(op=run + "-claim", task=t["id"], phase=t["phase"], profile=t["owner"],
                               actor="asesora" if i else "coord", action="claim", run=run, secret=secrets.token_hex(32))
                if i:
                    payload.update(advice="diagnose", topic="Comprobar datos", sha=t["head"])
                result = dispatch(repo, "step", payload)
                self.assertEqual(result["token"], dispatch(repo, "step", payload)["token"])
                done = dict(op=run + "-finish", task=t["id"], action="finish", run=run,
                            token=result["token"], evidence="Prueba completada")
                t = dispatch(repo, "step", done)["task"]
                self.assertTrue(dispatch(repo, "step", done)["duplicate"])
            self.assertEqual(t["runs_used"], 2)
            self.assertEqual(t["phase"], "execute")
            self.assertTrue(dispatch(repo, "validate")["valid"])
