from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import secrets
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from demo import demo, fixture, git
from dotkit.cli import dispatch
from dotkit.store import Store, Conflict
from dotkit.views import render


class Integration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="equipo con espacios ")
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)

    def test_one_project_one_task_retries_and_stable_views(self):
        req = fixture(self.repo)
        proposal = dispatch(self.repo, "propose", req)
        self.assertEqual(Store(self.repo).load(), (None, None))
        self.assertEqual(proposal["plan"]["execute"], ["backend"])
        first = dispatch(self.repo, "adopt", req)
        self.assertEqual(first["team"], proposal["team"])
        self.assertEqual(first["running"], [])
        self.assertEqual(set(first["required"]), {"backend", "review"})
        self.assertEqual(set(first["available"]), {"backend", "review", "performance"})
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        duplicate = dispatch(self.repo, "adopt", req)
        self.assertEqual(first["state_commit"], duplicate["state_commit"])
        self.assertTrue(duplicate["duplicate"])
        self.assertIn("quantity", git(self.repo, "show", "team-state:.team/TEAM.md"))
        self.assertIn("PED-1", git(self.repo, "show", "team-state:.team/BOARD.md"))
        for cmd, payload in (
            ("adopt", {**req, "task": {}}), ("reteam", {**req, "op": "b", "reason": "cambio"}),
            ("start", {"task": req["task"], "op": "c"}),
        ):
            with self.assertRaises(ValueError):
                dispatch(self.repo, cmd, payload)
        self.assertTrue(dispatch(self.repo, "validate")["valid"])

    def test_simultaneous_claims_and_semantic_retries(self):
        req = fixture(self.repo)
        data = dispatch(self.repo, "adopt", req)
        def compete(n):
            event = dict(action="claim", task="PED-1", op="claim"+n, phase="define", secret=secrets.token_hex(32),
                         profile=data["task"]["owner"], actor="a"+n, run="r"+n)
            try:
                return event, dispatch(self.repo, "step", event)
            except (Conflict, ValueError):
                return event, None
        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [(e, r) for e, r in pool.map(compete, ["1", "2"]) if r]
        (event, won), = winners
        self.assertNotIn(event["secret"], git(self.repo, "show", "team-state:.team/state.json"))
        self.assertEqual(len(won["running"]), 1)
        self.assertEqual(dispatch(self.repo, "step", event)["token"], won["token"])
        with self.assertRaises(ValueError):
            dispatch(self.repo, "step", {**event, "actor": "otro"})
        dispatch(self.repo, "pause", dict(op="stop", reason="Mantenimiento"))
        self.assertNotIn("token", dispatch(self.repo, "step", event))
        dispatch(self.repo, "resume", dict(op="go", reason="Turno detenido", stopped=True))
        self.assertTrue(dispatch(self.repo, "validate")["valid"])

    def test_between_tasks_reteam_and_reconcile_views(self):
        req = fixture(self.repo)
        del req["task"]
        dispatch(self.repo, "adopt", req)
        update = deepcopy(req)
        update.update(op="reconfig", reason="Se ha cancelado la medición de carga.")
        update["brief"]["needs"] = ["backend"]
        del update["brief"]["work"]["performance"]
        changed = dispatch(self.repo, "reteam", update)
        self.assertNotIn("performance", changed["available"])
        store = Store(self.repo)
        oid, state = store.load()
        views = render(state)
        views[".team/TEAM.md"] = "Cambio manual"
        store.save(oid, state, views, "corrupt view")
        with self.assertRaises(ValueError):
            dispatch(self.repo, "validate")
        dispatch(self.repo, "reconcile", dict(op="repair"))
        self.assertTrue(dispatch(self.repo, "validate")["valid"])

    def test_full_demo_with_idempotent_finish_and_close(self):
        result = demo(self.repo)
        self.assertTrue(result["valid"])
        self.assertEqual(result["closure"]["approved"], result["closure"]["integrated"])
        self.assertEqual([t["phase"] for t in result["turns"]], ["define","execute","verify","close"])

    def test_demo_reports_timeout_from_verification_child(self):
        run = subprocess.run

        def stuck_verification(argv, **kwargs):
            if argv[:4] == [sys.executable, "-I", "-B", "-c"]:
                self.assertEqual(kwargs["timeout"], 15)
                self.assertTrue(kwargs["check"])
                # Exercise a real timeout without waiting the full 15 seconds.
                return run(argv[:4] + ["import time; time.sleep(60)"], **dict(kwargs, timeout=0.1))
            return run(argv, **kwargs)

        with patch("subprocess.run", side_effect=stuck_verification):
            with self.assertRaisesRegex(SystemExit, r"La demo superó el límite de 0\.1 segundos"):
                runpy.run_module("demo", run_name="__main__")

    def test_inspection_stale_or_invalid(self):
        req = fixture(self.repo)
        req["brief"]["commit"] = "0"*40
        with self.assertRaises(ValueError):
            dispatch(self.repo, "adopt", req)
        path = Path(__file__).resolve().parents[1] / "dot.py"
        proc = subprocess.run([sys.executable, "-B", str(path), "adopt", "--repo", str(self.repo), "--input", "-"],
                              input=json.dumps(req).encode(), capture_output=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error", json.loads(proc.stderr))
        self.assertEqual(Store(self.repo).load(), (None, None))


if __name__ == "__main__":
    unittest.main()
