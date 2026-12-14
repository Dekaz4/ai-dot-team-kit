import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from dotchat import paperclip_engine as engine
from dotchat.gitops import git
from dotchat.hermes import HermesError, OpenRouterFreeClient, _read_completion_stream
from dotchat.router import bound_free_turn, select_route
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import MockHermesServer, MockPaperclipServer, _init_git_repo


class CompletionTransportTests(unittest.TestCase):
    def test_limit_switches_and_avoid_models_that_did_not_return_a_valid_patch(self):
        opts = {"auto": True, "primary_model": "one:free", "candidates": ["one:free", "two:free", "three:free"]}
        history = {}
        for index, name in enumerate(["one:free", "two:free", "three:free", "one:free", "two:free"]):
            history[str(index)] = {"phase": "execute", "provider": "openrouter", "state": "discarded" if name == "one:free" else "applied",
                                   "candidate_attempts": [{"candidate": name, "status": "stop"}]}
        self.assertEqual(bound_free_turn(opts, history, "execute"), {"candidate_limit": 1, "allowed_models": ["two:free"]})
        self.assertEqual(opts["primary_model"], "two:free")

    def test_incompatible_stored_model_uses_the_current_provider_and_risk_tier(self):
        opts = dict(phase="execute", paperclip_worker=True, work_spec_risk="high")
        free = select_route(provider="openrouter", requested_model="gpt-6.2-sol", **opts)
        paid = select_route(provider="openai", requested_model="retired:free", **opts)
        self.assertEqual((free["tier"], paid["tier"]), ("reasoning", "reasoning"))
        self.assertTrue(all(m.endswith(":free") or m == "openrouter/free" for m in free["candidates"]))
        self.assertFalse(any(m.endswith(":free") or m == "openrouter/free" for m in paid["candidates"]))

    def test_partial_stream_cannot_trigger_another_candidate(self):
        client = OpenRouterFreeClient("test")
        incomplete = [b'data: {"choices":[{"delta":{"content":"partial"}}]}\n', b'data: [DONE]\n']
        with patch.object(client, "models", return_value=["a:free", "b:free"]), patch.object(
            client, "_call_single_candidate", side_effect=lambda *a, **k:
            _read_completion_stream(incomplete, "run", "a:free", lambda *_: None)
        ) as send:
            with self.assertRaises(HermesError) as failed:
                client.chat_completion("run", "a:free", [])
        self.assertEqual(send.call_count, 1)
        self.assertEqual(failed.exception.kind, "truncated")
        self.assertEqual(len(failed.exception.candidate_attempts), 1)

    def test_retry_after_stops_chain_and_retired_models_are_excluded(self):
        client = OpenRouterFreeClient("test")
        rejected = urllib.error.HTTPError("http://test", 429, "", {"Retry-After": "47"}, io.BytesIO())
        with patch.object(client, "models", return_value=["a:free", "b:free"]), patch.object(
            client, "_call_single_candidate", side_effect=rejected
        ) as send:
            with self.assertRaises(HermesError) as failed:
                client.chat_completion("run", "retired:free", [], max_tokens=50)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(failed.exception.retry_after, 47)
        self.assertEqual(failed.exception.candidate_attempts[0]["candidate"], "a:free")

    def test_transport_preserves_small_budget(self):
        result = b'{"choices":[{"finish_reason":"stop","message":{"content":"ok"}}]}'
        client = OpenRouterFreeClient("test")
        with patch("dotchat.hermes._opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value.read.return_value = result
            client._call_single_candidate("a:free", [], max_tokens=48, reasoning_effort="low",
                                          run_id="run", idempotency_key="run")
            sent = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertEqual(sent["max_tokens"], 48)


class IncrementalDeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name) / "repo"
        base = _init_git_repo(repo)
        db = StoreDB(Path(temp.name) / "home")
        self.addCleanup(db.close)
        pc, hm = MockPaperclipServer(), MockHermesServer()
        self.addCleanup(pc.close)
        self.addCleanup(hm.close)
        room = db.register_or_adopt(repo, project_name="staged", attach_starter_team=True)
        db.set_api_key("paperclip", "", custom_url=pc.url)
        db.set_api_key("hermes", hm.api_key, custom_url=hm.url)
        room.set_engine("paperclip", {"base_url": pc.url, "hermes_url": hm.url})
        engine.sync_team(room)
        self.room, self.repo, self.hm, self.base = room, repo, hm, base

    def test_truncation_compact_creation_and_sha_bound_expansion(self):
        room, repo, hm, base = self.room, self.repo, self.hm, self.base
        task = engine.submit_request(room, title="Crea una aplicación interactiva", criteria=["Dos opciones"],
                                     path="examples/choices.html", create_path=True)["task"]
        html = "<!doctype html><html><body><button onclick='this.disabled=true'>Elegir</button></body></html>\n"
        prompts = []

        def produce(body):
            user = json.loads(body["messages"][1]["content"])
            prompts.append(user)
            strategy = user["strategy"]
            if strategy == "minimal":
                return {"finish_reason": "length", "text": '{"content":"incompleto'}
            if strategy == "minimal_compact":
                answer = html
            elif strategy == "expand":
                answer = json.dumps({"base_sha": user["base_sha"], "path": task["path"],
                                     "edits": [{"search": "</button>", "replace": "</button><button>Otra</button>"}]})
            else:
                answer = json.dumps({"decision": "approve", "sha": user["base_sha"], "criterion": "Dos opciones",
                                     "text": "El diff contiene ambas opciones."})
            return {"finish_reason": "stop", "text": answer, "usage": {"total_tokens": 25}}

        hm.next_response = produce
        failed = engine.run_next_turn(room)
        self.assertFalse(failed["accepted"])
        self.assertEqual(task["head_sha"], base)
        self.assertFalse(task["deliveries"])
        minimum = engine.run_next_turn(room)
        self.assertTrue(minimum["intermediate"])
        self.assertEqual(task["phase"], "execute")
        self.assertFalse(task["deliveries"])
        minimum_sha = task["head_sha"]
        self.assertEqual(git(repo, "show", minimum_sha + ":" + task["path"], raw=True), html.encode())
        expanded = engine.run_next_turn(room)
        self.assertTrue(expanded["accepted"], expanded.get("error"))
        self.assertEqual(expanded["delivery"]["parent_sha"], minimum_sha)
        self.assertEqual(git(repo, "rev-parse", task["head_sha"] + "^"), minimum_sha)
        self.assertEqual(engine.run_next_turn(room)["decision"], "approve")
        self.assertEqual([p["strategy"] for p in prompts], ["minimal", "minimal_compact", "expand", "review_diff"])
        self.assertIn("new file mode", prompts[-1]["diff"])
        self.assertNotIn("content", prompts[-1])
        self.assertEqual(task["approved_sha"], task["head_sha"])

    def test_split_expansion_runs_full_validation_on_last_group(self):
        room = self.room
        path = "choices.html"
        task = engine.submit_request(room, title="Crea una aplicación interactiva", criteria=["Elegir A", "Elegir B"],
                                     path=path, create_path=True)["task"]
        prompts = []
        def produce(body):
            user = json.loads(body["messages"][1]["content"])
            prompts.append(user)
            if len(prompts) == 2:
                return {"finish_reason": "length", "text": '{"edits":['}
            result = {"base_sha": user["base_sha"], "path": path}
            if len(prompts) == 1:
                result["content"] = "<!doctype html><html><body><button>Inicio</button></body></html>"
            else:
                label = user["criteria"][0]
                result["edits"] = [{"search": "</body>", "replace": f"<button>{label}</button></body>"}]
            return {"finish_reason": "stop", "text": json.dumps(result)}

        self.hm.next_response = produce
        with patch.object(engine, "execute_patch_locally", wraps=engine.execute_patch_locally) as apply:
            results = [engine.run_next_turn(room) for _ in range(4)]
        self.assertEqual([r.get("intermediate", False) for r in results], [True, False, True, False])
        self.assertEqual([c.kwargs["intermediate"] for c in apply.call_args_list], [True, True, False])
        self.assertEqual([p["criteria"] for p in prompts[-2:]], [["Elegir A"], ["Elegir B"]])
        self.assertEqual(task["phase"], "verify")
