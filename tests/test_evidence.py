"""Local inspection, scope enforcement and bounded executable fixtures."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dotchat import consult, evidence
from dotchat.gitops import apply_edits, git


class EvidenceTest(unittest.TestCase):
    def test_handoff_preserves_real_explanation_without_unsupported_claims(self):
        from dotchat.runtime import handoff
        self.assertEqual(handoff(None, "Lúa", "@Lúa, propongo acotar la espera. He ejecutado las pruebas.", "Revisa el cambio."),
                         "@Lúa, propongo acotar la espera.")
        self.assertEqual(handoff(None, "Vega", "He integrado la rama.", "Falta revisar."), "@Vega, Falta revisar.")

    def test_patch_needs_unique_text(self):
        for target in ("run()", "aa", None):
            with self.assertRaises(ValueError):
                apply_edits("run()\naaa\nrun()", [{"search": target, "replace": "safe()"}])
        self.assertEqual(apply_edits("one run()\ntwo run()", [
            {"search": "two run()", "replace": "two safe()"}]), "one run()\ntwo safe()")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        git(self.repo, "init", "-q")

    def commit(self, path, content):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content.encode("utf8"))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "fixture")
        return git(self.repo, "rev-parse", "HEAD")

    def test_imperative_intent_is_not_inferred_from_questions_or_negation(self):
        for order in ("Mejorad este proyecto.", "Dekaz, mejora esto", "Mejóralo", "Implementa una mejora",
                      "Mejorad el código por favor", "Quiero que mejores este proyecto"):
            self.assertTrue(consult.requested(order), order)
            self.assertTrue(consult.execute_requested(order), order)
        for idea in ("¿Qué mejorarías?", "Revisa el código", "Propón una mejora", "¿Puedes mejorar este proyecto?"):
            self.assertTrue(consult.requested(idea), idea)
            self.assertFalse(consult.execute_requested(idea), idea)
        for other in ("No mejores el proyecto", "Mejora esto si te doy permiso", "¿Mejorad este proyecto?",
                      "Ejecuta comandos", "Ya me dijeron que mejora el código", "Mejorad este proyecto sin tocar nada"):
            self.assertFalse(consult.execute_requested(other), other)

    def test_recovers_specific_test_and_rejects_nearby_and_stale_edits(self):
        path = "tests/test_cli.py"
        old = ("import subprocess\nclass Integration:\n"
               "    def test_demo(self):\n        subprocess.run(['demo'], timeout=5)\n"
               "    def test_invalid(self):\n        proc = subprocess.run(['adopt'], capture_output=True)\n"
               "        self.assertEqual(proc.returncode, 2)\n")
        base = self.commit(path, old)
        report = consult.recover_report(self.repo, base, path, "Limitar la espera del proceso externo")
        self.assertEqual((report["symbol"], report["line"], report["is_test"]),
                         ("Integration.test_invalid", 6, True))
        self.assertEqual(consult.inspect(self.repo, base)["anchor"], report["anchor"])
        self.assertIsNone(consult.recover_report(self.repo, base, path, "Un encargo manual"))
        fixed = old.replace("capture_output=True", "capture_output=True, timeout=10")
        self.assertIn("10 s", evidence.validate_change(path, old, "\n" + fixed, report))
        for change in (old.replace("timeout=5", "timeout=2"), fixed.replace("adopt", "demo"),
                       fixed.replace("timeout=5", "timeout=6"), fixed.replace("10", "None"),
                       fixed.replace("10", "True"), fixed.replace("10", "0"), fixed.replace("10", "-1"),
                       fixed.replace("10", "1e999"), fixed.replace("10", "user_input()"),
                       fixed.replace("self.assertEqual(proc.returncode, 2)", "pass")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                evidence.validate_change(path, old, change, report)
        with self.assertRaises(ValueError):
            evidence.validate_change("other.py", old, fixed, report)
        with self.assertRaises(ValueError):
            evidence.validate_change(path, "\n" + old, fixed, report)

    def test_archived_rejection_skips_same_finding_after_title_and_line_changes(self):
        path = "tests/test_cli.py"
        original = ("import subprocess\nclass Integration:\n"
                    "    def test_invalid(self):\n        subprocess.run(['adopt'])\n"
                    "    def test_another(self):\n        subprocess.run(['status'])\n")
        base = self.commit(path, original)
        rejected = self.commit(path, original.replace("['adopt'])", "['adopt'], timeout=15)"))
        current = self.commit(path, "# A comment shifts the original lines\n" + original)
        withdrawn = dict(base=base, title="Limitar la espera del proceso externo", criteria=["Criterio anterior"],
                         reviews=[dict(decision="reject", sha=rejected)])
        before = consult.inspect(self.repo, current)
        self.assertEqual(before["symbol"], "Integration.test_invalid")
        self.assertNotEqual(before["title"], withdrawn["title"])
        excluded = consult._withdrawn_findings(self.repo, [withdrawn])
        self.assertEqual(excluded, {consult._finding_identity(before)})
        after = consult.inspect(self.repo, current, withdrawn=[withdrawn])
        self.assertEqual((after["rule"], after["symbol"]), ("timeout", "Integration.test_another"))

        # A manually cancelled task without a rejection has no finding to exclude.
        self.assertEqual(consult._withdrawn_findings(self.repo, [dict(withdrawn, reviews=[])]), set())

    def test_unverified_claims_do_not_appear_as_receipts_or_leak_location(self):
        room = SimpleNamespace(store=SimpleNamespace(members={"a": {"name": "Vega"}, "b": {"name": "Lúa"}}))
        turn = dict(lead="a", reviewer="b", step=0,
                    report=dict(fact="Falta un límite de espera.", line=3, symbol="private_name",
                                path="local.py", criteria=["Probar la demora", "Conservar la salida"]))
        for statement in ("He ejecutado las pruebas.", "**Las pruebas han pasado.**", "Ya está integrado.",
                          "Los tests están en verde.", "Apruebo esta versión", "All tests passed"):
            self.assertNotIn(statement, consult.chat_text(room, None, statement))
            for step in range(3):
                reply = consult.chat_text(room, dict(turn, step=step), statement)
                self.assertNotIn(statement, reply)
                self.assertNotIn("private_name", reply)
                self.assertNotIn("local.py", reply)
        valid = "@Lúa, ¿qué comprobarías si el envío tarda demasiado?"
        self.assertEqual(consult.chat_text(room, turn, valid), valid)
        recommendation = "Comprueba el código de retorno y revisa la salida."
        self.assertEqual(consult.chat_text(room, None, f"He ejecutado las pruebas. {recommendation}"), recommendation)
        for claim, dependent in (("He ejecutado las pruebas.", "Sin errores."),
                                 ("He integrado el cambio.", "Ya puedes usarlo.")):
            self.assertNotIn(dependent, consult.chat_text(room, None, f"{claim} {dependent}"))

    def test_verify_checks_exact_candidate_with_isolated_probes_never_launching_repo(self):
        path = "app.py"
        marker = self.repo / "executed"
        old = (f"from pathlib import Path\nPath({str(marker)!r}).touch()\n"
               "import subprocess\ndef fetch():\n    subprocess.run(['do-not-execute'])\n")
        report = consult.inspect(self.repo, self.commit(path, old))
        self.assertEqual(report["rule"], "timeout")
        self.assertFalse(report["is_test"])
        candidate = self.commit(path, old.replace("'])", "'], timeout=9)"))
        bad = self.commit(path, old.replace("fetch()", "other()"))
        self.assertFalse(evidence.verify_revision(self.repo, bad, path, report)["ok"])
        result = evidence.verify_revision(self.repo, candidate, path, report)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["tested"])
        self.assertIn("aislado", result["summary"])
        self.assertIn("No se ejecutó el código", result["summary"])
        self.assertFalse(marker.exists())
        with patch("dotchat.evidence._probe", side_effect=OSError()):
            self.assertFalse(evidence.verify_revision(self.repo, candidate, path, report)["ok"])

    def test_two_identical_commands_and_two_identical_function_names(self):
        path = "tool.py"
        old = ("import subprocess\nclass A:\n    def run(self):\n"
               "        subprocess.run(cmd)\n        subprocess.run(cmd)\n"
               "class B:\n    def run(self):\n        subprocess.run(cmd)\n")
        report = consult.inspect(self.repo, self.commit(path, old))
        self.assertEqual(report["symbol"], "A.run")
        lines = old.splitlines(keepends=True)
        for offset in (4, 7):
            changed = lines.copy()
            changed[offset] = changed[offset].replace("(cmd)", "(cmd, timeout=7)")
            with self.assertRaisesRegex(ValueError, "timeout"):
                evidence.validate_change(path, old, "".join(changed), report)
        evidence.validate_change(path, old, old.replace("(cmd)", "(cmd, timeout=7)", 1), report)

    def test_mutable_default_must_be_the_right_parameter(self):
        old = "def first(x=[], *, y={}):\n    return x, y\n"
        path = "api.py"
        report = consult.inspect(self.repo, self.commit(path, old))
        self.assertEqual(report["rule"], "mutable-default")
        with self.assertRaises(ValueError):
            evidence.validate_change(path, old, old.replace("y={}", "y=None"), report)
        with self.assertRaises(ValueError):
            evidence.validate_change(path, old, old.replace("x=[]", "x=None"), report)
        good = old.replace("x=[]", "x=None").replace("    return", "    if x is None: x = []\n    return")
        verified = evidence.verify_revision(self.repo, self.commit(path, good), path, report)
        self.assertTrue(verified["ok"])
        self.assertFalse(verified["tested"])
        self.assertIn("estática", verified["summary"])

    def test_documentation_must_not_modify_other_logic(self):
        old = "def add(a, b):\n    return a + b\n"
        path = "add.py"
        report = consult.inspect(self.repo, self.commit(path, old))
        new = old.replace("    return", "    \"Add numbers.\"\n    return")
        evidence.validate_change(path, old, new, report)
        with self.assertRaises(ValueError):
            evidence.validate_change(path, old, new.replace("+", "-"), report)

    def test_inspection_does_not_stop_at_first_32_files(self):
        for i in range(35):
            (self.repo / f"lib{i}.py").write_bytes(b"answer = 42\n")
        path = "tests/test_hidden.py"
        report = consult.inspect(self.repo, self.commit(path, "import subprocess\nsubprocess.run(cmd)\n"))
        self.assertEqual(report["path"], path)
        self.assertEqual(report["count"], 36)
        self.assertFalse(report["partial"])
        self.assertIn("timeout", json.dumps(report))

    def test_docs_only_project_offers_a_draft_without_guessing_a_code_change(self):
        base = self.commit("README.md", "Install with the desktop setup wizard.\n")
        report = consult.inspect(self.repo, base, include_docs=True)
        self.assertEqual(report["language"], "Markdown")
        self.assertFalse(report["actionable"])
        self.assertTrue(report["editable"])
