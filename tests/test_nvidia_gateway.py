import io
import json
import unittest
from unittest.mock import patch

from dotchat.hermes import HermesError, NvidiaHermesClient, profile_policy
from dotchat.router import NVIDIA_NANO_MODEL


MODEL = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
ULTRA = "nvidia/nemotron-3-ultra-550b-a55b"
OPTIONS = "/api/model/options?include_unconfigured=false&refresh=false"
CAPS = {
    "object": "hermes.api_server.capabilities", "platform": "hermes-agent",
    "features": {"model_options": True},
    "endpoints": {"model_options": {"method": "GET", "path": "/api/model/options"}},
}


class NvidiaGatewayTests(unittest.TestCase):
    def setUp(self):
        self.client = NvidiaHermesClient(api_key="gateway-test-only")
        self.providers = [{"slug": "nvidia", "models": [MODEL, "third-party/model"]}]
        self.calls = []
        self.missing = set()

        def request(method, path, payload=None, **options):
            self.calls.append((method, path, payload, options))
            if path in self.missing:
                raise HermesError("not_found", "missing", status=404)
            if path == "/health":
                return {"status": "ok"}
            if path == "/v1/capabilities":
                return CAPS
            if path == OPTIONS:
                return {"providers": self.providers}
            if path == "/v1/chat/completions":
                return {"model": payload["model"], "choices": [{"message": {"content": "respuesta"}}]}
            if path == "/v1/runs":
                return {"state": "running", "run_id": "gateway-run"}
            self.fail(f"Unexpected request {method} {path}")
        self.client._request_json = request
        self.message = [{"role": "user", "content": "mensaje de prueba"}]

    def test_inventory_preflight_reports_only_configured_nvidia_without_inference(self):
        info = self.client.verify(required_model=MODEL)
        self.assertEqual(info["models"], [MODEL])
        self.assertEqual(info["selected_model"], MODEL)
        self.assertEqual(info["transport"], "hermes")
        self.assertEqual([path for _, path, _, _ in self.calls], ["/health", "/v1/capabilities", OPTIONS])
        self.providers = []
        with self.assertRaisesRegex(HermesError, "NVIDIA_API_KEY"):
            self.client.verify(required_model=MODEL)
        with self.assertRaisesRegex(HermesError, "NVIDIA_API_KEY"):
            self.client.chat_completion("after-gateway-change", MODEL, self.message)
        self.assertFalse(any(method == "POST" for method, _, _, _ in self.calls))
        with self.assertRaises(HermesError):
            NvidiaHermesClient("https://10.example.com")

    def test_auto_uses_advertised_ultra_for_health_chat_and_execution(self):
        self.providers = [{"slug": "nvidia", "models": [ULTRA, "nvidia/llama-nemotron-embed-1b-v2", ULTRA]},
                          {"slug": "openrouter", "models": [MODEL]}]
        info = self.client.verify(required_model="auto")
        self.assertEqual(info["models"], [ULTRA])
        self.assertEqual(info["selected_model"], ULTRA)
        self.assertTrue(all(method == "GET" for method, _, _, _ in self.calls))
        route = self.client.resolve_model(MODEL, automatic=True)
        self.assertEqual(route, ULTRA)
        self.client.chat_completion("chat-auto", "auto", self.message)
        self.client.start_run("run-auto", route, self.message, profile_policy("developer"))
        self.assertEqual([(path, body["provider"], body["model"]) for method, path, body, _ in self.calls
                          if method == "POST"], [("/v1/chat/completions", "nvidia", ULTRA), ("/v1/runs", "nvidia", ULTRA)])

    def test_manual_pin_is_preserved_and_absence_blocks_generation(self):
        self.providers[0]["models"] = [ULTRA, MODEL]
        self.assertEqual(self.client.resolve_model(MODEL, automatic=False), MODEL)
        self.providers[0]["models"] = [ULTRA]
        with self.assertRaisesRegex(HermesError, MODEL):
            self.client.verify(required_model=MODEL)
        with self.assertRaisesRegex(HermesError, NVIDIA_NANO_MODEL):
            self.client.chat_completion("pinned", NVIDIA_NANO_MODEL, self.message)
        self.assertFalse(any(method == "POST" for method, _, _, _ in self.calls))

    def test_empty_or_non_chat_inventory_cannot_be_verified(self):
        for unavailable in ([], ["nvidia/llama-nemotron-embed-1b-v2", "openai/gpt-oss-120b"]):
            with self.subTest(unavailable=unavailable):
                self.providers = [{"slug": "nvidia", "models": unavailable},
                                  {"slug": "nvidia", "is_user_defined": True, "models": [ULTRA]}]
                with self.assertRaisesRegex(HermesError, "apto para chat"):
                    self.client.verify()
                self.assertEqual(self.client.models(), [])
                self.assertFalse(any(method == "POST" for method, _, _, _ in self.calls))

    def test_native_run_pins_provider_and_never_uses_gateway_default(self):
        self.client.start_run("run-test", MODEL, self.message, profile_policy("developer"))
        method, path, payload, _ = self.calls[-1]
        self.assertEqual((method, path), ("POST", "/v1/runs"))
        self.assertEqual((payload["model"], payload["provider"]), (MODEL, "nvidia"))
        self.assertNotIn("api_key", payload)
        self.assertNotIn("base_url", payload)
        with self.assertRaises(HermesError):
            self.client.start_run("other-run", "gpt-6-luna", self.message, profile_policy("developer"))
        self.assertEqual(sum(m == "POST" for m, _, _, _ in self.calls), 1)

    def test_native_to_chat_and_chat_to_native_fallback_keep_provider(self):
        self.missing = {"/v1/runs"}
        res = self.client.start_run("test-a", MODEL, self.message, profile_policy("developer"))
        self.assertEqual(res["text"], "respuesta")
        self.missing = {"/v1/chat/completions"}
        res = self.client.chat_completion("test-b", MODEL, self.message)
        self.assertEqual(res["state"], "running")
        posts = [(path, body["provider"], body["model"]) for method, path, body, _ in self.calls if method == "POST"]
        self.assertEqual(posts, [(path, "nvidia", MODEL) for path in
                                 ("/v1/runs", "/v1/chat/completions", "/v1/chat/completions", "/v1/runs")])

    def test_stream_keeps_provider_and_uses_gateway_auth_and_session_identity(self):
        stream = io.BytesIO(
            ('data: ' + json.dumps({"model": MODEL, "choices": [{"delta": {"content": "hola"}, "finish_reason": "stop"}]})
             + '\n\ndata: [DONE]\n').encode())
        stream.headers = {"Content-Type": "text/event-stream"}
        with patch("dotchat.hermes._opener") as opener:
            opener.return_value.open.return_value = stream
            result = self.client.chat_completion("nvidia-stream", MODEL, self.message, on_delta=lambda *args: None)
            req = opener.return_value.open.call_args.args[0]
        self.assertEqual(result["text"], "hola")
        self.assertEqual(json.loads(req.data)["provider"], "nvidia")
        self.assertEqual(req.get_header("Authorization"), "Bearer gateway-test-only")
        self.assertEqual(req.get_header("X-hermes-session-key"), "paperclip:run:nvidia-stream")

    def test_changed_runtime_is_rejected(self):
        msg = {"state": "completed", "model": MODEL, "runtime": {"provider": "openai-api", "model": MODEL}}
        with patch.object(self.client, "_request_json", return_value=msg), self.assertRaises(HermesError):
            self.client.get_run("nvidia-run")
        with self.assertRaises(HermesError):
            self.client._normalize_chat_response({"model": NVIDIA_NANO_MODEL}, "test-run", MODEL)
        stream = io.BytesIO(b'data: {"kind":"provider_fallback","text":"cambio de proveedor"}\n')
        stream.headers = {"Content-Type": "text/event-stream"}
        with patch("dotchat.hermes._opener") as opener, self.assertRaises(HermesError):
            opener.return_value.open.return_value = stream
            self.client.chat_completion("nvidia-stream", MODEL, self.message, on_delta=lambda *args: None)

    def test_gateway_with_no_provider_selection_capability_never_receives_project_text(self):
        with patch.object(self.client, "capabilities", return_value={"features": {"model_options": True}}):
            with self.assertRaises(HermesError):
                self.client.chat_completion("nvidia-run", MODEL, self.message)
        self.assertFalse(any(method == "POST" for method, _, _, _ in self.calls))
