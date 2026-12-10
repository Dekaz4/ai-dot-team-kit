import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dotchat.hermes import HermesError, OpenRouterFreeClient
from dotchat import paperclip_engine as engine
from dotchat.gitops import git
from dotchat.router import select_route
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import MockPaperclipServer, _init_git_repo


class FreeDiscoveryTransportTests(unittest.TestCase):
    def setUp(self):
        self.bodies = []
        self.responses = []
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                if self.path.endswith("/key"):
                    self.wfile.write(b'{"data":{"label":"local-fixture"}}')
                    return
                self.wfile.write(json.dumps({"data": [
                    {"id": "fast-reasoning:free", "supported_parameters": ["reasoning", "response_format"]},
                    {"id": "text:free", "supported_parameters": ["response_format"]},
                    {"id": "paid", "supported_parameters": ["response_format"]},
                    {"id": "vision:free", "architecture": {"output_modalities": ["image"]}},
                ]}).encode())

            def do_POST(self):
                fixture.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                code, headers, body = fixture.responses.pop(0)
                self.send_response(code)
                for name, value in headers:
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.client = OpenRouterFreeClient("fixture", f"http://127.0.0.1:{server.server_port}")
        self.route = select_route(provider="openrouter", phase="discovery", paperclip_worker=True)

    def send(self, candidates):
        return self.client.chat_completion("chat-turn", candidates[0], [{"role": "user", "content": "JSON"}],
                    max_tokens=self.route["max_tokens"], reasoning_effort=self.route["reasoning_effort"],
                    discovery_candidates=candidates, on_delta=lambda *_: None)

    def test_select_json_capable_text_model_and_keep_budget_for_acknowledged_length(self):
        candidates = self.client.discovery_candidates(self.route)
        self.assertEqual(candidates, ["text:free", "fast-reasoning:free"])
        self.responses = [(200, [("Content-Type", "text/event-stream")],
            b'data: {"choices":[{"finish_reason":"length"}],"usage":{"total_tokens":5026}}\n\ndata: [DONE]\n')]
        receipt = self.send(candidates)
        self.assertEqual(len(self.bodies), 1)
        self.assertEqual(receipt["finish_reason"], "length")
        self.assertEqual(receipt["usage"]["total_tokens"], 5026)
        self.assertEqual(self.bodies[0]["max_tokens"], 1600)
        self.assertEqual(self.bodies[0]["response_format"], {"type": "json_object"})
        self.assertNotIn("reasoning", self.bodies[0])
        previous = receipt["candidate_attempts"][-1]["candidate"]
        self.assertEqual(self.client.discovery_candidates(self.route, previous=previous)[0], "fast-reasoning:free")
        fixed = dict(self.route, auto=False, primary_model="text:free")
        self.assertEqual(self.client.discovery_candidates(fixed, previous=previous), ["text:free"])

    def test_rate_limit_partial_stream_and_provider_errors_each_make_one_request(self):
        candidates = self.client.discovery_candidates(self.route)
        scenarios = [
            ("quota", 429, (429, [("Retry-After", "90")], b"{}")),
            ("uncertain", 502, (502, [], b"Bad Gateway")),
            ("truncated", 0, (200, [("Content-Type", "text/event-stream")],
                b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')),
            ("stream_error", 429, (200, [("Content-Type", "text/event-stream")],
                b'data: {"error":{"code":429,"message":"stream closed"}}\n\n')),
        ]
        for kind, status, response in scenarios:
            with self.subTest(kind=kind):
                self.client = OpenRouterFreeClient("fixture-" + kind, self.client.base_url)
                self.responses = [response]
                previous = len(self.bodies)
                with self.assertRaises(HermesError) as failed:
                    self.send(candidates)
                self.assertEqual((failed.exception.kind, failed.exception.status), (kind, status))
                self.assertEqual(len(self.bodies), previous + 1)
                if kind == "quota":
                    self.assertEqual(failed.exception.retry_after, 90)

    def test_upstream_rejection_switches_once_despite_retry_after_and_preserves_fixed_selection(self):
        fixed = dict(self.route, auto=False, primary_model="text:free")
        candidates = self.client.discovery_candidates(self.route)
        upstream = {"error": {"message": "Provider returned error", "metadata": {
            "provider_name": "Fixture", "raw": "text:free is temporarily rate-limited upstream."}}}
        success = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
        self.responses = [(429, [("Retry-After", "90")], json.dumps(upstream).encode()),
                          (200, [], json.dumps(success).encode())]
        receipt = self.send(candidates)
        self.assertEqual([body["model"] for body in self.bodies], ["text:free", "fast-reasoning:free"])
        self.assertEqual(receipt["candidate_attempts"][0]["rate_limit_scope"], "upstream")
        reopened = OpenRouterFreeClient("fixture", self.client.base_url)
        self.assertEqual(reopened.discovery_candidates(self.route), ["fast-reasoning:free"])
        with self.assertRaises(HermesError) as waiting:
            reopened.discovery_candidates(fixed)
        self.assertEqual(waiting.exception.rate_limit_scope, "upstream")
        self.assertEqual(waiting.exception.candidate_attempts, [])
        self.assertEqual(waiting.exception.model, "text:free")
        reopened.raise_if_rate_limited()  # A different free model remains eligible.
        with patch("dotchat.hermes.time.time", return_value=waiting.exception.retry_after_until + 1):
            self.assertEqual(reopened.discovery_candidates(fixed), ["text:free"])

    def test_quota_and_ambiguous_limits_pause_all_candidates_and_survive_client_recreation(self):
        reset = int(time.time()) + 600
        denied = {"error": {"code": 429, "message": "Rate limit exceeded: free-models-per-day", "metadata": {
            "headers": {"X-RateLimit-Reset": str(reset * 1000)}}}}
        opaque = {"error": {"message": "Too many requests", "metadata": {"provider_name": "Fixture"}}}
        for scope, body, status in (("account", denied, 429), ("unknown", opaque, 429), ("account", denied, 200)):
            with self.subTest(scope=scope, status=status):
                identity = f"credential-{scope}-{status}"
                self.client = OpenRouterFreeClient(identity, self.client.base_url)
                self.responses = [(status, [], json.dumps(body).encode())]
                count = len(self.bodies)
                with self.assertRaises(HermesError) as received:
                    self.send(self.client.discovery_candidates(self.route))
                error = received.exception
                self.assertEqual(error.rate_limit_scope, scope)
                self.assertEqual(len(error.candidate_attempts), 1)
                self.assertEqual(len(self.bodies), count + 1)
                self.assertEqual(error.model, "text:free")
                self.assertEqual(error.rate_limit_identity, self.client.rate_limit_identity)
                self.assertGreater(error.retry_after, 0)
                if scope == "account":
                    self.assertAlmostEqual(error.retry_after_until, reset, delta=1.2)
                for _ in range(2):
                    reopened = OpenRouterFreeClient(identity, self.client.base_url)
                    with patch.object(reopened, "models", side_effect=AssertionError("unexpected network")), \
                            self.assertRaises(HermesError) as blocked:
                        reopened.discovery_candidates(self.route)
                    self.assertEqual(blocked.exception.retry_after_until, error.retry_after_until)
                    self.assertEqual(blocked.exception.candidate_attempts, [])
                OpenRouterFreeClient(identity + "-separate", self.client.base_url).raise_if_rate_limited()
                self.assertEqual(len(self.bodies), count + 1)

    def test_restoring_a_wait_does_not_replace_a_longer_wait(self):
        now = time.time()
        with patch("dotchat.hermes.time.time", return_value=now):
            self.client.restore_rate_limit("account", "text:free", now + 30)
            self.client.restore_rate_limit("account", "text:free", now + 2)
            snapshot = self.client.rate_limit_snapshot()
            self.assertEqual(snapshot, [{"model": "text:free", "scope": "account", "retry_after_until": now + 30}])
        with patch("dotchat.hermes.time.time", return_value=now + 31):
            self.client.raise_if_rate_limited()
            self.assertEqual(self.client.rate_limit_snapshot(), [])

    def test_busca_mejoras_recovers_one_free_diagnostic_on_its_selected_revision(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        repo = root / "repo"
        _init_git_repo(repo)
        (repo / "dotkit").mkdir()
        git(repo, "mv", "app.py", "dotkit/cli.py")
        cli = repo / "dotkit" / "cli.py"
        cli.write_text(cli.read_text(encoding="utf-8") + "\ndef main(name='equipo'):\n    return greet(name)\n", encoding="utf-8")
        test = repo / "test_app.py"
        test.write_text(test.read_text(encoding="utf-8").replace("from app import", "from dotkit.cli import"), encoding="utf-8")
        (repo / "dot.py").write_text("from dotkit.cli import main\n\nif __name__ == '__main__':\n    main()\n", encoding="utf-8")
        (repo / "prototype.html").write_text("<html><body>Studio</body></html>", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "prototype")
        sha = git(repo, "rev-parse", "HEAD")
        room_db = StoreDB(root / "state")
        self.addCleanup(room_db.close)
        paperclip = MockPaperclipServer()
        self.addCleanup(paperclip.close)
        room = room_db.register_or_adopt(repo, project_name="Free discovery", attach_starter_team=True)
        room_db.set_api_key("paperclip", "", custom_url=paperclip.url)
        room_db.set_api_key("openrouter", "fixture", custom_url=self.client.base_url)
        room.set_engine("paperclip", {"base_url": paperclip.url})
        room.d["paperclip"]["llm_provider"] = "openrouter"
        engine.sync_team(room, hermes_client=self.client)
        note = "En dotkit/cli.py:5 propongo quitar espacios a name. Probaría que ' Ana ' devuelve 'hola Ana'."
        responses = [
            ("length", '{"text":"respuesta parcial', 5026),
            ("stop", note, 80),
        ]
        for finish, reply, tokens in responses:
            data = {"choices": [{"message": {"content": reply}, "finish_reason": finish}], "usage": {"total_tokens": tokens}}
            self.responses.append((200, [("Content-Type", "application/json")], json.dumps(data).encode()))

        message = room.human("Busca mejoras")
        args = dict(text="Busca mejoras", message_id=message, max_hops=0, allow_auto_execute=False,
                    hermes_client=self.client)
        result = engine.handle_chat_message(room, **args)
        self.assertEqual(len(result["replies"]), 1)
        self.assertEqual(result["replies"][0]["text"], note)
        self.assertEqual(result["replies"][0]["proposal"]["line"], 5)
        self.assertEqual(result["replies"][0]["proposal"]["criteria"], ["Probaría que ' Ana ' devuelve 'hola Ana'."])
        self.assertEqual([body["model"] for body in self.bodies], ["text:free", "fast-reasoning:free"])
        self.assertEqual([body["max_tokens"] for body in self.bodies], [1600, 1600])
        self.assertEqual(self.bodies[0]["response_format"], {"type": "json_object"})
        self.assertNotIn("response_format", self.bodies[1])
        first, retry = [json.dumps(body["messages"], ensure_ascii=False) for body in self.bodies]
        self.assertLess(len(retry), len(first))
        self.assertIn(sha, retry)
        evidence = json.loads(self.bodies[1]["messages"][1]["content"])["evidence"]
        self.assertEqual((evidence["path"], evidence["line"], evidence["via"]), ("dotkit/cli.py", 4, "dot.py"))
        notices = [e["evidence"] for e in room.events() if (e.get("evidence") or {}).get("kind") == "compact_chat_retry"]
        self.assertEqual([(e["file"], e["revision"]) for e in notices], [("dotkit/cli.py", sha)])
        self.assertNotIn("respuesta parcial", retry)
        self.assertEqual(sum(r["tokens"] for r in room.d["paperclip"]["accounted_runs"].values()), 5106)
        self.assertTrue(engine.handle_chat_message(room, **args)["duplicate"])
        self.assertEqual(len(self.bodies), 2)
