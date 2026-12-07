import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from dotkit.inspection import inspect_project


class InspectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "graphics-game-studio"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Inspection Test")
        self.git("config", "user.email", "inspect@example.invalid")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, stderr=subprocess.PIPE).strip()

    def put(self, path, text):
        target = self.repo / path
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "-f", "--", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD").decode()

    def test_uses_versioned_content_and_reports_actual_checkout(self):
        self.put("README.md", "Objetivo del servicio: exportar datos.\nRequiere Python 3.11.")
        self.put("src/api.py", "from fastapi import FastAPI\nimport sqlite3")
        self.put("tests/test_api.py", "import pytest")
        self.put("pyproject.toml", "[project]")
        self.put(".github/workflows/check.yml", "name: Test")
        sha = self.commit()
        before = (self.repo / ".git/index").read_bytes()
        result = inspect_project(self.repo)
        self.assertFalse(result["dirty"])
        self.assertEqual(result["branch"], "main")
        self.assertEqual(result["commit"], sha)
        self.assertEqual(result["languages"], {"Python": 2})
        self.assertEqual(result["tools"], ["GitHub Actions", "Python"])
        self.assertEqual(result["source"], ["src/api.py"])
        self.assertEqual(result["tests"], ["tests/test_api.py"])
        self.assertEqual(result["docs"], ["README.md"])
        self.assertEqual({s["kind"] for s in result["signals"]}, {"code", "doc"})
        self.assertNotIn("graphics", json.dumps(result))
        self.assertEqual(before, (self.repo / ".git/index").read_bytes())
        self.put("README.md", "Objetivo distinto.")
        self.put("unknown.js", "import React")
        result = inspect_project(self.repo, sha)
        self.assertTrue(result["dirty"])
        self.assertIn("exportar datos", json.dumps(result))
        self.assertNotIn("distinto", json.dumps(result))
        self.assertNotIn("unknown.js", json.dumps(result))

    def test_skip_secrets_generated_binaries_and_bound_samples(self):
        self.put(".env.md", "Requiere hidden")
        self.put("creds/secrets.md", "Objetivo hidden")
        self.put("README.md", "Requiere token hidden\nGoal: https://example.com/hidden\n"
                              "Goal: mypass=hidden\nRestricción de latencia.")
        self.put("binary.md", "Goal: hidden\x00")
        self.put("vendor/hidden.py", "from fastapi import FastAPI")
        self.put("huge.md", "Objetivo hidden" + "x" * 70000)
        for n in range(55):
            self.put(f"src/very_long_path/inside_application/module_{n}.py", "import sqlite3")
        self.commit()
        result = inspect_project(self.repo)
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["source"]), 50)
        self.assertEqual(result["languages"]["Python"], 55)
        self.assertNotIn("hidden", json.dumps(result))
        self.assertIn("latencia", json.dumps(result))
        self.assertNotIn("Servicio HTTP", json.dumps(result))

    def test_no_filters_execution_or_code_imports(self):
        self.put(".gitattributes", "*.py filter=trap")
        self.put("tool.py", "open('IMPORTED', 'w').close()")
        self.commit()
        self.git("config", "filter.trap.clean", "echo unsafe > FILTERED; cat")
        self.put("tool.py", "print('changed')")
        self.assertTrue(inspect_project(self.repo)["dirty"])
        self.assertFalse((self.repo / "FILTERED").exists())
        self.assertFalse((self.repo / "IMPORTED").exists())

    def test_invalid_revision_and_detached_head(self):
        with self.assertRaises(ValueError):
            inspect_project(self.repo)
        self.put("README.md", "Goal: portability.")
        sha = self.commit()
        self.git("checkout", "-q", "--detach", sha)
        self.assertIsNone(inspect_project(self.repo)["branch"])
        for revision in ("", "--help", "missing", "HEAD\x00", None):
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                inspect_project(self.repo, revision)
