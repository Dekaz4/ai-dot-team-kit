"""Acceptance checks for the offline dashboard and CLI using temporary Git projects."""
from copy import deepcopy
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

from demo import demo, fixture, git
from dotkit.cli import dispatch
from dotkit.dashboard import export, load_local, render_dashboard
from dotkit.store import Store


class Dashboard(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="dotkit panel ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.repo = self.root / "uno"
        self.repo.mkdir()
        self.file = self.root / "panel.html"

    def active(self):
        req = fixture(self.repo)
        dispatch(self.repo, "adopt", req, now=1000)
        dispatch(self.repo, "step", dict(action="claim", op="turno", task="PED-1", actor="verificador",
                                         phase="define", profile="review", run="turno-1",
                                         secret="a"*64), now=1001)
        return load_local(self.repo)

    def test_live_pending_expired_and_paused(self):
        state = self.active()
        page = render_dashboard([state], 1002)
        for expected in ("Instantánea", "En ejecución", "En espera", "En reserva", "verificador",
                         "3 disponibles · 2 en la tarea · 1 en ejecución"):
            self.assertIn(expected, page)
        self.assertNotIn("a"*64, page)
        self.assertNotIn(state["active"]["claim"]["token_hash"], page)
        self.assertNotIn("token_hash", page)
        self.assertNotIn(str(self.repo), page)
        late = render_dashboard([state], state["active"]["claim"]["expires"])
        self.assertIn("Turno vencido", late)
        self.assertNotIn("En ejecución", late)
        self.assertIn("0 en ejecución", late)
        dispatch(self.repo, "pause", dict(op="stop", reason="evidencia privada 123"), now=1004)
        page = render_dashboard([load_local(self.repo)], 1005)
        self.assertIn("En pausa", page)
        self.assertNotIn("evidencia privada 123", page)
        self.assertNotIn("En ejecución", page)
        dispatch(self.repo, "resume", dict(op="go", reason="turno detenido", stopped=True), now=1006)
        self.assertIn("Turno pendiente", render_dashboard([load_local(self.repo)], 1007))

    def test_untrusted_fields_are_not_executable(self):
        state = self.active()
        original = deepcopy(state)
        state["config"]["brief"]["project"] = '<script>alert("x")</script>'
        state["active"]["title"] = '<img src=x onerror=alert(1)>'
        state["active"]["criteria"] = ["C:\\Users\\private\\notes.md", "/home/me/confidential", "token=secret"]
        state["active"]["runs"][0]["evidence"] = "private log"
        page = render_dashboard([state], 1002)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("&lt;img", page)
        self.assertEqual(page.count("<script>"), 1)
        for forbidden in ("<img", "private log", "notes.md", "confidential", "token=secret",
                          original["active"]["claim"]["token_hash"]):
            self.assertNotIn(forbidden, page)
        self.assertIn("default-src 'none'", page)

    def test_multiple_projects_cli_and_unchanged_refs(self):
        self.active()
        another = self.root / "dos"
        another.mkdir()
        req = fixture(another)
        req["brief"]["project"] = "Pedidos del norte"
        del req["task"]
        dispatch(another, "adopt", req)
        before = [git(p, "show-ref") for p in (self.repo, another)]
        tool = Path(__file__).resolve().parents[1] / "dot.py"
        proc = subprocess.run([sys.executable, "-B", str(tool), "dashboard", "--repo", str(self.repo),
                               "--repo", str(another), "--output", str(self.file)], capture_output=True, check=True)
        self.assertEqual(json.loads(proc.stdout)["projects"], 2)
        page = self.file.read_text(encoding="utf-8")
        self.assertEqual(page.count("<article "), 2)
        self.assertIn("Pedidos del norte", page)
        self.assertIn("Sin mejora activa", page)
        self.assertIn('type="search"', page)
        self.assertEqual(before, [git(p, "show-ref") for p in (self.repo, another)])
        self.assertFalse(git(self.repo, "status", "--porcelain"))
        self.assertFalse(git(another, "status", "--porcelain"))

    def test_cached_remote_without_a_network_connection(self):
        req = fixture(self.repo)
        dispatch(self.repo, "adopt", req)
        base, s = Store(self.repo).load()
        s["remote"] = "origin"
        blob = subprocess.run(["git", "-C", str(self.repo), "hash-object", "-w", "--stdin"],
                              input=json.dumps(s).encode(), check=True, capture_output=True).stdout.decode().strip()
        git(self.repo, "read-tree", base)
        git(self.repo, "update-index", "--add", "--cacheinfo", "100644", blob, ".team/state.json")
        tree = git(self.repo, "write-tree")
        cached = git(self.repo, "commit-tree", tree, "-p", base, "-m", "Copia sin conexión")
        git(self.repo, "update-ref", "refs/remotes/origin/team-state", cached)
        export([self.repo], self.file, "origin")
        self.assertIn("Copia local de origin", self.file.read_text(encoding="utf-8"))

    def test_invalid_sources_and_outputs_do_not_overwrite(self):
        self.file.write_text("conservar", encoding="utf-8")
        with self.assertRaises(ValueError):
            export([self.repo], self.file)
        self.assertEqual(self.file.read_text(encoding="utf-8"), "conservar")
        with self.assertRaises(ValueError):
            export([self.repo], self.repo / "dot.py")

    def test_mixed_sources_emit_partial_snapshot_from_portable(self):
        self.active()
        missing = self.root / "private-missing-repo"
        before = git(self.repo, "show-ref")
        tool = Path(__file__).resolve().parents[1] / "dotkit.pyz"
        proc = subprocess.run([sys.executable, "-B", str(tool), "dashboard", "--repo", str(missing),
                               "--repo", str(self.repo), "--output", str(self.file)], capture_output=True, check=True)
        result = json.loads(proc.stdout)
        self.assertEqual((result["projects"], result["omitted"]), (1, 1))
        page = self.file.read_text(encoding="utf-8")
        self.assertIn("Vista parcial: 1 de 2 proyectos disponibles", page)
        self.assertIn("Proyectos omitidos: 1", page)
        self.assertEqual(page.count("<article "), 1)
        self.assertIn("verificador", page)
        self.assertNotIn("private-missing-repo", page)
        self.assertNotIn(str(self.root), page)
        self.assertEqual(before, git(self.repo, "show-ref"))

    def test_all_sources_missing_preserves_existing_snapshot(self):
        self.file.write_bytes(b"previous snapshot")
        with self.assertRaisesRegex(ValueError, "ningún proyecto"):
            export([self.repo, self.root / "another-missing"], self.file)
        self.assertEqual(self.file.read_bytes(), b"previous snapshot")

    def test_invalid_cached_state_is_omitted_not_exposed(self):
        self.active()
        bad = self.root / "invalid-state"
        bad.mkdir()
        dispatch(bad, "adopt", fixture(bad))
        base = git(bad, "rev-parse", "team-state")
        blob = subprocess.run(["git", "-C", str(bad), "hash-object", "-w", "--stdin"],
                              input=b'{"private-field": "private-content"}',
                              check=True, capture_output=True).stdout.decode().strip()
        git(bad, "read-tree", base)
        git(bad, "update-index", "--add", "--cacheinfo", "100644", blob, ".team/state.json")
        tree = git(bad, "write-tree")
        commit = git(bad, "commit-tree", tree, "-p", base, "-m", "Invalid local test state")
        git(bad, "update-ref", "refs/heads/team-state", commit)
        refs = [git(p, "show-ref") for p in (self.repo, bad)]
        self.assertEqual(export([self.repo, bad], self.file)["omitted"], 1)
        page = self.file.read_text(encoding="utf-8")
        self.assertNotIn("private-content", page)
        self.assertNotIn("private-field", page)
        self.assertEqual(refs, [git(p, "show-ref") for p in (self.repo, bad)])

    def test_closed_task_reports_actual_history(self):
        summary = demo(self.repo)
        export([self.repo], self.file)
        page = self.file.read_text(encoding="utf-8")
        self.assertIn("Última mejora integrada", page)
        self.assertIn("revision-independiente", page)
        self.assertIn(summary["closure"]["integrated"][:10], page)
        self.assertIn("0 en la tarea · 0 en ejecución", page)
        self.assertNotIn("En ejecución", page)


if __name__ == "__main__":
    unittest.main()
