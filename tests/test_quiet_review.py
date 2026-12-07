"""Exercise the Dot's local Git reader without launching the desktop client."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from dotchat.gitops import git
from dotchat.quiet_review import inspect_local


class QuietReview(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name) / "proyecto con espacios"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "--initial-branch=main")

    def commit(self, files):
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf8"))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "fixture")
        return git(self.repo, "rev-parse", "HEAD")

    def test_no_checkout_or_provider_access_and_only_static_findings(self):
        sha = self.commit({"app.py": "import subprocess\nsubprocess.run(['private-command'])\n",
                           "tests/test_api.py": "def total(items=[]): return items\n"})
        (self.repo / "app.py").write_text("dirty = True\n", encoding="utf8")
        with patch.dict(os.environ, {"OPENAI_API_KEY": "dummy-value", "GH_TOKEN": "private",
                                     "GIT_DIR": "wrong"}), patch.object(subprocess, "run", wraps=subprocess.run) as run:
            report = inspect_local(self.repo, "Revisa los tiempos de espera", target="main")
        self.assertEqual(report["revision"], sha)
        self.assertEqual(report["archivos"], 2)
        self.assertFalse(report["parcial"])
        self.assertEqual(report["hallazgos"][0]["ruta"], "app.py")
        self.assertEqual(report["hallazgos"][0]["linea"], 2)
        self.assertNotIn("private-command", json.dumps(report))
        self.assertEqual((self.repo / "app.py").read_text(), "dirty = True\n")
        self.assertEqual(len(run.call_args_list), 3)
        for call in run.call_args_list:
            args = call.args[0]
            self.assertEqual(args[0], "git")
            self.assertTrue(args[1].startswith("--git-dir="))
            self.assertTrue(set(args).intersection({"rev-parse", "ls-tree", "cat-file"}))
            self.assertNotIn("cwd", call.kwargs)
            self.assertEqual(call.kwargs["env"]["GIT_ALLOW_PROTOCOL"], "")
            self.assertFalse({"OPENAI_API_KEY", "GH_TOKEN", "GIT_DIR"} & call.kwargs["env"].keys())
            self.assertEqual(call.kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def test_focus_on_named_file_and_skip_hidden_binary_and_credentials(self):
        old = self.commit({"src/sala.py": "def go(items=[]): pass\n",
                           ".hidden/other.py": "# TODO\n", "config/token.py": "# TODO\n",
                           "notes.txt": "# TODO\n", "src/data.py": "\0binary\n",
                           "src/login.py": "v='ghp_" + "x" * 40 + "'\n# TODO\n"})
        self.commit({"src/sala.py": "pass\n"})
        focused = inspect_local(self.repo, "¿Puedes revisar #src/sala.py?", target=old)
        self.assertEqual(focused["relacionados"], ["src/sala.py"])
        self.assertEqual(focused["archivos"], 1)
        self.assertIn("mutable", focused["hallazgos"][0]["motivo"])
        now = inspect_local(self.repo, target="refs/heads/main")
        self.assertEqual(set(now["relacionados"]), {"notes.txt", "src/sala.py"})
        self.assertTrue(now["parcial"])
        self.assertEqual([h["ruta"] for h in now["hallazgos"]], ["notes.txt"])
        self.assertNotIn("ghp_", json.dumps(now))
        missing = inspect_local(self.repo, "revisa inexistente.py")
        self.assertEqual(missing["archivos"], 0)
        self.assertFalse(missing["hallazgos"])

    def test_bounded_scan_prioritizes_relevant_file_and_rejects_revision_expressions(self):
        files = {f"a/{n}.py": "pass\n" for n in range(270)}
        files["z/pagos.py"] = "import requests\nrequests.get('https://example.invalid')\n"
        self.commit(files)
        result = inspect_local(self.repo, "Revisa pagos")
        self.assertTrue(result["parcial"])
        self.assertEqual(result["archivos"], 256)
        self.assertEqual(result["hallazgos"][0]["ruta"], "z/pagos.py")
        self.assertEqual(result["relacionados"][0], "z/pagos.py")
        for target in ("--help", "HEAD:api.py", "main~2", "refs/heads/team-state"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                inspect_local(self.repo, target=target)
