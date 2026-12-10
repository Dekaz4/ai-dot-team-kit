"""Replay the car-game incident using only local HTTP doubles and disposable Git refs."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from dotchat import paperclip_engine as engine
from dotchat.gitops import git
from dotchat.store import StoreDB
from dotkit.canvas_game import browser_path
from tests.test_paperclip_hermes import MockHermesServer, MockPaperclipServer, _init_git_repo


@unittest.skipUnless(browser_path(), "Requires a Chromium browser for the driving acceptance gate")
class RacingAcceptance(unittest.TestCase):
    def test_truncate_restart_expand_review_and_integrate(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        tmp = Path(work.name)
        repo, home = tmp / "repo", tmp / "db"
        original = os.environ.get("DOTCHAT_RACING_BASE_REPO")
        if original:
            # Only read the historical objects. All refs, index entries and new objects are local.
            repo.mkdir()
            git(repo, "init", "-b", "main")
            objects = git(original, "rev-parse", "--path-format=absolute", "--git-path", "objects")
            (repo / ".git/objects/info/alternates").write_bytes((Path(objects).as_posix() + "\n").encode())
            base = git(original, "rev-parse", "733e28eb36^{commit}")
            git(repo, "update-ref", "refs/heads/main", base)
            git(repo, "read-tree", "-mu", "HEAD")
        else:
            base = _init_git_repo(repo)

        pc, hm = MockPaperclipServer(), MockHermesServer()
        self.addCleanup(pc.close)
        self.addCleanup(hm.close)
        db = StoreDB(home)
        self.addCleanup(lambda: db.close())
        room = db.register_or_adopt(repo, project_name="Aceptación de conducción", attach_starter_team=True)
        db.set_api_key("paperclip", "", custom_url=pc.url)
        db.set_api_key("hermes", hm.api_key, custom_url=hm.url)
        room.set_engine("paperclip", {"base_url": pc.url, "hermes_url": hm.url})
        engine.sync_team(room)
        path = "examples/juego-coches.html"
        game = (Path(__file__).resolve().parents[1] / path).read_text(encoding="utf-8")
        criteria = ["Canvas con coche y tráfico en movimiento", "Dirección con flechas y WASD",
                    "Aceleración y velocidad creciente", "Puntos, colisión y reinicio con R"]
        task = engine.submit_request(room, title="Crear un juego de coches autónomo", criteria=criteria,
                                     path=path, create_path=True, request_id="racing-replay")["task"]
        self.assertEqual(task["base_sha"], base)
        anchor = "  distance += pace * dt;"
        start = game.index(anchor)
        end = game.index("\n}", start)
        traffic_patch = game[start:end]
        minimum = game[:start] + anchor + game[end:]
        calls = []

        def produce(body):
            user = json.loads(body["messages"][1]["content"])
            strategy = user["strategy"]
            calls.append(strategy)
            if strategy == "minimal":
                return {"finish_reason": "length", "text": '{"content":"...', "usage": {"total_tokens": 25}}
            if strategy == "minimal_compact":
                text = minimum
            elif strategy == "expand":
                text = json.dumps({"path": path, "base_sha": user["base_sha"],
                                   "edits": [{"search": anchor, "replace": traffic_patch}]})
            else:
                self.assertEqual(strategy, "review_diff")
                text = json.dumps({"decision": "approve", "sha": user["base_sha"],
                                   "criterion": criteria[1], "text": "Se verificó la conducción sobre este SHA."})
            return {"finish_reason": "stop", "text": text, "usage": {"total_tokens": 25}}

        hm.next_response = produce
        self.assertFalse(engine.run_next_turn(room)["accepted"])
        self.assertEqual(task["head_sha"], base)
        self.assertFalse(task["deliveries"])
        room_id = room.id
        db.close()
        db = StoreDB(home)
        room = db.rooms[room_id]
        task = room.d["paperclip"]["active_task"]
        self.assertTrue(engine.run_next_turn(room)["intermediate"])
        minimum_sha = task["head_sha"]
        result = engine.run_next_turn(room)
        self.assertTrue(result.get("accepted"), result.get("error") or result.get("reason"))
        sha = task["head_sha"]
        self.assertEqual(git(repo, "rev-parse", sha + "^"), minimum_sha)
        self.assertTrue(result["delivery"]["tests"]["ok"])
        self.assertEqual(engine.run_next_turn(room)["decision"], "approve")
        self.assertEqual(task["approved_sha"], sha)
        self.assertEqual(calls, ["minimal", "minimal_compact", "expand", "review_diff"])
        self.assertTrue(engine.integrate_delivery(room, sha)["integrated"])
        self.assertEqual(git(repo, "rev-parse", "main"), sha)
        self.assertEqual((repo / path).read_text(encoding="utf-8"), game)
        if original:
            print(f"Reproducción aislada: {base[:10]} -> {minimum_sha[:10]} -> {sha[:10]}; "
                  f"{len(calls)} turnos del simulador, SHA aprobado e integrado.")
