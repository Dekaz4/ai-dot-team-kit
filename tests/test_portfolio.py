"""A single Git scan feeds a bounded discussion. No repository code or real model is run."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from demo import fixture
from dotchat import consult
from dotchat.gitops import git
from dotchat.providers import build_messages
from dotchat.store import StoreDB
from dotkit.cli import dispatch


class PortfolioTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        self.req = fixture(self.repo)

    def commit(self, files):
        for name, code in files.items():
            file = self.repo / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(code.encode())
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "fixture")
        return git(self.repo, "rev-parse", "HEAD")

    def test_portfolio_is_priority_ordered_bounded_and_aggregates_similar_findings(self):
        sha = self.commit({
            "api.py": "def private_function(value=[]):\n    return value\n",
            "tests/test_demo.py": "import subprocess\n" + "subprocess.run(cmd)\n" * 120,
            "lib/a.py": "async def read():\n    time.sleep(3)\n",
            "lib/b.py": "def get():\n    requests.get('private-address')\n",
            "service.ts": "items.forEach(async row => await save(row));\n",
            "password.py": "def ignored(arg=[]):\n    return arg\n",
        })
        candidates = consult.inspect_candidates(self.repo, sha)
        self.assertEqual(candidates[0], consult.inspect(self.repo, sha))
        self.assertEqual([c["rule"] for c in candidates],
                         ["mutable-default", "blocking-async", "network-timeout", "async-foreach"])
        self.assertEqual(candidates[0]["occurrences"], 1)
        self.assertTrue(all(c["sha"] == sha and c["priority"] == "high" for c in candidates))
        self.assertFalse(any(c["editable"] or c["actionable"] for c in candidates[1:]))
        avoid = [dict(title=candidates[0]["title"], criteria=candidates[0]["criteria"], reviews=[])]
        next_candidates = consult.inspect_candidates(self.repo, sha, withdrawn=avoid)
        self.assertFalse(any(c["rule"] == "mutable-default" for c in next_candidates))
        self.assertEqual(next_candidates[0]["rule"], "timeout")
        self.assertEqual(next_candidates[0]["occurrences"], 120)

    def test_module_rotation_and_visible_partial_coverage(self):
        files = {f"first/f{i}.py": "n = 2\n" for i in range(260)}
        files["second/handler.py"] = "def find(rows=[]):\n    return rows\n"
        sha = self.commit(files)
        report = consult.inspect(self.repo, sha)
        self.assertEqual((report["path"], report["count"], report["partial"]), ("second/handler.py", 256, True))

    def test_recently_closed_timeout_moves_to_another_module(self):
        original = "import subprocess\nsubprocess.run(one)\nsubprocess.run(two)\n"
        base = self.commit({"tests/test_1.py": original, "tests/test_2.py": original})
        head = self.commit({"tests/test_1.py": original.replace("run(one)", "run(one, timeout=5)")})
        history = [dict(title="Limitar la espera del proceso en la prueba · ejemplo", base=base, head=head)]
        findings = consult.inspect_candidates(self.repo, head, history=history)
        self.assertEqual((findings[0]["path"], findings[0]["occurrences"]), ("tests/test_2.py", 3))
        self.assertEqual(sum(c["rule"] == "timeout" for c in findings), 1)

    def test_unavailable_editor_preserves_inspection_without_enabling_changes(self):
        sha = self.commit({"api.py": "def find(rows=[]):\n    return rows\n"})
        with patch("dotchat.consult.source", side_effect=ValueError("cannot edit")):
            report = consult.inspect(self.repo, sha)
        self.assertFalse(report["editable"])
        self.assertEqual(report["rule"], "mutable-default")

    def test_review_hypotheses_are_local_and_respect_control_flow(self):
        code = ("import requests\nasync def fetch(items):\n"
                "    def helper():\n        time.sleep(1)\n"
                "    for item in items:\n        db.execute('select id from rows')\n"
                "        any(n for n in items)\n"
                "    requests.get(address, timeout=3)\n"
                "marker = 'FIXME'\n")
        found = list(consult._review_signals("Python", code))
        self.assertEqual(found, [("query-loop", 6), ("repeated-scan", 7), ("blocking-async", 8)])
        sha = self.commit({"api.py": code})
        candidates = consult.inspect_candidates(self.repo, sha)
        self.assertFalse(candidates[0]["actionable"])
        self.assertFalse(any(c["rule"] == "todo" for c in candidates))
        self.assertEqual(list(consult._review_signals("Python", "requests.get(url, timeout=1)\n")), [])
        self.assertEqual(list(consult._review_signals("Python", "requests.get(url, **kwargs)\n")), [])

    def test_debate_is_scoped_to_one_snapshot_and_keeps_locations_local(self):
        self.req.pop("task")
        dispatch(self.repo, "adopt", self.req)
        sha = self.commit({"api.py": "def internal_name(value=[]):\n    return value\n",
                           "submod/gateway.py": "requests.get('private-address')\n"})
        db = StoreDB(self.repo.parent / "private")
        self.addCleanup(db.close)
        room = db.register(self.repo)
        for role, name in (("backend", "Ana"), ("review", "Leo")):
            room.attach(db.member(name, role, "bridge", model="test"))
        turn = consult.team(room, room.human("Busca mejoras"))
        self.assertEqual(turn["report"], turn["candidates"][0])
        self.assertEqual(turn["sha"], sha)
        for step, cue in enumerate(("Compara", "[REVISAR]", "objeción")):
            turn.update(step=step, review_block=step == 2)
            prompt = {"instructions": "Diagnóstico"}
            prompt["format"] = consult.prepare(room, turn, prompt)
            self.assertIn(cue, prompt["format"])
            self.assertEqual(prompt["alternatives"][0]["number"], 2)
            _, messages = build_messages({"prompt": json.dumps(prompt)})
            payload = messages[0]["content"]
            self.assertIn("alternatives", payload)
            for private in ("gateway.py", "api.py", "internal_name", "private-address", "requests.get"):
                self.assertNotIn(private, payload)
        inspections = [e for e in room.events() if e.get("inspection")]
        self.assertEqual(len(inspections), 1)
        self.assertEqual(inspections[0]["options"][1]["path"], "submod/gateway.py")
        self.assertNotIn("internal_name", json.dumps(inspections))

    def test_search_intent_does_not_convert_questions_into_change_requests(self):
        for msg in ("Busca mejoras", "Busca una mejora", "Busca otra mejora", "Busca varias mejoras en el proyecto",
                    "Dekaz, propón mejoras", "Quiero que busques la siguiente mejora"):
            self.assertTrue(consult.delegation_requested(msg), msg)
            self.assertTrue(consult.requested(msg), msg)
            self.assertFalse(consult.execute_requested(msg), msg)
        for msg in ("Solo analiza", "Solo analiza el proyecto", "¿Puedes buscar mejoras?", "Compruébalo",
                    "¿Busca una mejora?", "¿Qué mejoras propones?", "Revisa el código y propón una mejora"):
            self.assertFalse(consult.delegation_requested(msg), msg)
            self.assertTrue(consult.requested(msg), msg)
        for msg in ("No busques mejoras", "Busca mejoras sin aplicar nada", "Busca una mejora si te doy permiso"):
            self.assertFalse(consult.delegation_requested(msg), msg)
