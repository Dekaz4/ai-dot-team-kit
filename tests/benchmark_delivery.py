"""Replay three fixed assignments on the same Git revision, without provider traffic.

Run with python -m tests.benchmark_delivery. Token receipts are synthetic and
charge one unit per four UTF-8 bytes of the actual messages and reply.
"""
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from dotchat import paperclip_engine as engine
from dotchat.gitops import git, source
from dotchat.hermes import OpenRouterFreeClient
from dotchat.router import PROVIDER_TIER_MODELS
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import MockHermesServer, MockPaperclipServer, _init_git_repo


CASES = (
    ("breve", "Cambia VALUE a 2", ["VALUE vale 2"], "other.py"),
    ("creacion", "Crea una aplicación interactiva de selección", ["Contiene dos botones", "Permite elegir"], "choices.html"),
    ("complejo", "Arquitectura de normalización compartida entre módulos",
     ["El saludo elimina espacios", "La normalización está en other.py", "Se conserva el saludo ordinario"], "app.py"),
)
MINIMUM = '<!doctype html><html><body><button onclick="this.disabled=true">Uno</button></body></html>'


def example_answer(case, user, turns):
    sha = user["base_sha"]
    if user["phase"] == "verify":
        return "stop", json.dumps({"decision": "approve", "criterion": "Criterios del encargo",
                                   "sha": sha, "text": "Cambio revisado."})
    if case == "creacion":
        strategy = user.get("strategy")
        # A listener which requests a full application receives a cut response.
        if turns == 1 or strategy not in ("minimal_compact", "expand"):
            return "length", '{"content":"<!doctype html><html><body>'
        if strategy == "minimal_compact":
            return "stop", MINIMUM
        payload = {"edits": [{"search": "</button>", "replace": "</button><button>Dos</button>"}]}
    elif case == "breve":
        payload = {"edits": [{"search": "VALUE = 1", "replace": "VALUE = 2"}]}
    else:
        payload = {"changes": [
            {"path": "app.py", "edits": [
                {"search": "def greet(name):", "replace": "from other import clean\n\ndef greet(name):"},
                {"search": "'hola ' + name", "replace": "'hola ' + clean(name)"}]},
            {"path": "other.py", "edits": [{"search": "VALUE = 1", "replace": "VALUE = 1\n\ndef clean(name):\n    return name.strip()"}]},
        ]}
    return "stop", json.dumps({"base_sha": sha, "path": user["path"], **payload})


def behavior(repo, head, case):
    if case == "breve":
        return [source(repo, head, "other.py").strip() == "VALUE = 2"]
    if case == "creacion":
        html = source(repo, head, "choices.html") if git(repo, "ls-tree", head, "--", "choices.html") else ""
        return [html.count("<button") == 2, 'onclick="this.disabled=true"' in html]
    with tempfile.TemporaryDirectory() as testdir:
        for path in ("app.py", "other.py"):
            (Path(testdir) / path).write_text(source(repo, head, path), encoding="utf-8")
        result = subprocess.run(["python", "-B", "-c",
            "from app import greet; import other; import json; print(json.dumps([greet(' X ')=='hola X',"
            "hasattr(other, 'clean'), greet('X')=='hola X']))"],
            cwd=testdir, capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def measure(root, origin, case, title, criteria, path):
    repo = root / case
    shutil.copytree(origin, repo)
    db = StoreDB(root / (case + "-db"))
    pc, hm = MockPaperclipServer(), MockHermesServer()
    try:
        room = db.register_or_adopt(repo, project_name=case, attach_starter_team=True)
        db.set_api_key("paperclip", "", custom_url=pc.url)
        db.set_api_key("hermes", hm.api_key, custom_url=hm.url)
        room.set_engine("paperclip", {"base_url": pc.url, "hermes_url": hm.url})
        room.d["paperclip"]["llm_provider"] = "openrouter"
        key = OpenRouterFreeClient("fixture", base_url="http://127.0.0.1:1")
        catalog = list(dict.fromkeys(m for tier in PROVIDER_TIER_MODELS["openrouter"].values() for m in tier))
        turns = []

        def candidate(model, messages, **options):
            user = json.loads(messages[1]["content"])
            finish, text = example_answer(case, user, len(turns) + 1)
            tokens = math.ceil((len(json.dumps(messages, ensure_ascii=False).encode()) + len(text.encode())) / 4)
            turns.append((model, tokens))
            return {"model": model, "state": "completed", "finish_reason": finish,
                    "text": text, "usage": {"total_tokens": tokens, "cost_usd": 0.0}}

        with patch.object(key, "models", return_value=catalog), patch.object(key, "verify", return_value={"ok": True}), \
                patch.object(key, "_call_single_candidate", side_effect=candidate):
            engine.sync_team(room, hermes_client=key)
            task = engine.submit_request(room, title=title, criteria=criteria, path=path,
                        create_path=(case == "creacion"), extra_paths=["other.py"] if case == "complejo" else [],
                        hermes_client=key)["task"]
            start = time.monotonic()
            for _ in range(8):
                if task["state"] in ("approved", "blocked", "review_stop", "uncertain"):
                    break
                engine.run_next_turn(room, hermes_client=key)
            elapsed = time.monotonic() - start
        passed = behavior(repo, task["head_sha"], case)
        return {"case": case, "base": task["base_sha"], "phase": task["state"], "passed": sum(passed),
                "criteria": len(passed), "approved": len(task["approvals"]), "seconds": round(elapsed, 2),
                "calls": len(turns), "fixture_tokens": sum(t for _, t in turns), "cost_usd": 0.0}
    finally:
        db.close()
        pc.close()
        hm.close()


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        origin = root / "origin"
        with patch.dict(os.environ, GIT_AUTHOR_DATE="2026-01-01T12:00:00Z", GIT_COMMITTER_DATE="2026-01-01T12:00:00Z"):
            _init_git_repo(origin)
        for case in CASES:
            print(json.dumps(measure(root, origin, *case)), flush=True)


if __name__ == "__main__":
    main()
