"""Read real Git blobs but never execute a candidate module."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from dotchat import evidence, impact
from dotchat.gitops import git


class Decision(unittest.TestCase):
    DASHBOARD = ("import subprocess\nclass Dashboard:\n"
                 "    def test_invalid_cached_state_is_omitted_not_exposed(self):\n"
                 "        proc = subprocess.run(['git', 'status'], check=True)\n"
                 "        self.assertEqual(proc.returncode, 0)\n")

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.room = SimpleNamespace(root=Path(tmp.name))
        git(self.room.root, "init", "-q")

    def commit(self, content):
        f = self.room.root / self.path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(content.encode())
        git(self.room.root, "add", ".")
        git(self.room.root, "commit", "-qm", "fixture")
        return git(self.room.root, "rev-parse", "HEAD")

    def inspect(self, path="tests/test_dashboard.py", code=DASHBOARD, rule="timeout"):
        self.path = path
        self.base = self.commit(code)
        test = evidence.is_test_file(path)
        finding = next(x for x in evidence.signals("Python", code, test) if x["rule"] == rule)
        self.report = dict(finding, path=path, sha=self.base, language="Python", is_test=test)

    def decide(self, content, *, manual, tested=True, stale=False):
        head = self.commit(content)
        task = dict(base=self.base, head=head)
        work = dict(path=self.path, report=self.report,
                    proof=dict(ok=True, tested=tested, sha=self.base if stale else head))
        result, reason = impact.assess(self.room, task, work)
        self.assertEqual(result, manual, reason)
        self.assertTrue(reason)
        return reason

    def test_isolated_dashboard_timeout_needs_current_probe(self):
        self.inspect()
        fixed = self.DASHBOARD.replace("check=True", "check=True, timeout=10")
        self.decide(fixed, manual=False)
        reason = self.decide(fixed.replace("10", "20"), manual=True, tested=False)
        self.assertIn("proceso de ensayo", reason)
        self.decide(fixed.replace("10", "30"), manual=True, stale=True)
        self.decide(fixed.replace("10", "0.00001"), manual=True)
        self.assertIn("36000 s", self.decide(fixed.replace("10", "36000"), manual=True))

    def test_extra_changes_and_weakened_tests_are_not_small(self):
        self.inspect()
        fixed = self.DASHBOARD.replace("check=True", "check=True, timeout=10")
        for change in (fixed + "other = True\n", fixed.replace("check=True", "check=False"),
                       fixed.replace("self.assertEqual(proc.returncode, 0)", "pass"),
                       fixed.replace("        self.assert", "        if False: self.assert"),
                       fixed + "# pragma: no cover\n", fixed + "# extra\n" * 90):
            with self.subTest(change=change[-30:]):
                self.decide(change, manual=True)
        (self.room.root / "another.txt").write_text("outside scope", encoding="utf8")
        self.decide(fixed, manual=True)

    def test_timeout_plus_new_regression_tests_in_the_same_test_class(self):
        original = """import subprocess
import unittest
class Checks(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo, stderr=subprocess.PIPE).strip()

    def test_existing(self):
        self.assertTrue(self.repo)
"""
        self.inspect("tests/test_checks.py", original)
        fixed = original.replace("import unittest", "import unittest\nfrom unittest.mock import patch")
        fixed = fixed.replace("stderr=subprocess.PIPE", "stderr=subprocess.PIPE, timeout=10")
        changes = """
    def test_timeout(self):
        command = ['git', 'status', '--short']
        error = subprocess.TimeoutExpired(command, 10)
        with patch.object(subprocess, 'check_output', side_effect=error) as run:
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                self.git('status', '--short')
        run.assert_called_once_with(command, cwd=self.repo, stderr=subprocess.PIPE, timeout=10)
        self.assertIs(caught.exception, error)

    def test_status(self):
        self.assertEqual(self.git('config', '--get', 'user.name'), b'Test')
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            self.git('config', '--local', '--get', 'foo.missing')
        self.assertEqual(caught.exception.returncode, 1)
"""
        self.assertIn("estática", self.decide(fixed + changes, manual=False))
        for unsafe in (changes.replace("'status', '--short'", "'push', 'origin'"),
                       changes.replace("test_status", "test_existing"),
                       changes.replace("def test_status", "@run_on_import()\n    def test_status"),
                       changes.replace("command =", "self.command ="),
                       changes.replace("patch.object(subprocess", "patch.object(other"),
                       changes.replace("side_effect=error", "side_effect=os.remove"),
                       changes.replace("self.git('status', '--short')", "self.elsewhere()"),
                       changes + "        subprocess.run(['example'])\n",
                       changes + "import os\n"):
            with self.subTest(change=unsafe[-40:]):
                self.assertIn("el ensayo no cubre", self.decide(fixed + unsafe, manual=True))

    def test_sensitive_location_and_mode_change(self):
        fixed = self.DASHBOARD.replace("check=True", "check=True, timeout=10")
        self.inspect("migrations/patch.py")
        self.decide(fixed, manual=True)
        self.inspect()
        git(self.room.root, "config", "core.filemode", "false")
        git(self.room.root, "update-index", "--chmod=+x", self.path)
        self.decide(fixed, manual=True)

    def test_docstring_only(self):
        code = "def foo(a):\n    return a+1\n"
        self.inspect("lib.py", code, "docstring")
        fixed = code.replace("    return", '    """Add one."""\n    return')
        self.decide(fixed, manual=False, tested=False)
        self.decide(fixed.replace("+1", "+2"), manual=True)
        self.decide(fixed.replace("Add one.", ">>> foo(5)"), manual=True)

    def test_internal_default_but_not_public_signature_or_unrelated_logic(self):
        code = "def _collect(items=[]):\n    return items\n"
        self.inspect("lib.py", code, "mutable-default")
        fixed = "def _collect(items=None):\n    if items is None:\n        items = []\n    return items\n"
        self.decide(fixed, manual=False, tested=False)
        self.decide(fixed.replace("items = []", "items = [1]"), manual=True)
        self.inspect("lib.py", code.replace("_collect", "collect"), "mutable-default")
        self.decide(fixed.replace("_collect", "collect"), manual=True)
