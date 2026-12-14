import io
import json
import unittest
from unittest.mock import patch

from dotchat.hermes import HermesClient, HermesError, NvidiaHermesClient
from dotchat.nvidia import NVIDIA_BASE_URL, NVIDIA_DEFAULT_MODEL, NvidiaNemotronClient


CLIENTS = (HermesClient, NvidiaHermesClient, NvidiaNemotronClient)
MESSAGES = [{"role": "user", "content": "Revisa el proyecto."}]


class SlowCompletions(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.enterContext(patch("dotchat.nvidia._CATALOGS", {}))
        self.enterContext(patch("dotchat.nvidia._REJECTED_MODELS", {}))
        self.enterContext(patch("dotchat.hermes._MODELS_CACHE", {}))
        for module in ("dotchat.hermes", "dotchat.nvidia"):
            self.enterContext(patch(module + "._opener")).return_value.open.side_effect = self.respond

    def respond(self, request, timeout):
        path = request.selector.split("?")[0]
        self.requests.append((path, timeout))
        stream = False
        if path.endswith("/chat/completions"):
            # Simulate a slow first token without sleeping or contacting either service.
            if timeout < (100 if request.full_url.startswith(NVIDIA_BASE_URL) else 42):
                raise TimeoutError
            stream = json.loads(request.data).get("stream")
            data = {"choices": [{"delta" if stream else "message": {"content": "Listo"}, "finish_reason": "stop"}]}
        elif path == "/v1/capabilities":
            data = {"object": "hermes.api_server.capabilities", "platform": "hermes-agent",
                    "features": {"model_options": True},
                    "endpoints": {"model_options": {"method": "GET", "path": "/api/model/options"}}}
        elif path == "/api/model/options":
            data = {"providers": [{"slug": "nvidia", "models": [NVIDIA_DEFAULT_MODEL]}]}
        elif path == "/v1/models":
            data = {"data": [{"id": NVIDIA_DEFAULT_MODEL}]}
        elif path in ("/health", "/v1/runs", "/v1/runs/check", "/v1/runs/check/stop"):
            data = {"status": "ok"}
        else:
            self.fail(path)
        body = json.dumps(data).encode()
        response = io.BytesIO(b"data: " + body + b"\n\ndata: [DONE]\n\n" if stream else body)
        response.headers = {"Content-Type": "text/event-stream" if stream else "application/json"}
        response.status = 200
        return response

    def test_slow_chat_receives_one_answer_with_or_without_streaming(self):
        for client_type in CLIENTS:
            for streaming in (False, True):
                with self.subTest(client=client_type, streaming=streaming):
                    self.requests.clear()
                    client = client_type(api_key="fixture")
                    deltas = []
                    result = client.chat_completion("slow", NVIDIA_DEFAULT_MODEL, MESSAGES,
                                                    on_delta=(lambda delta, _: deltas.append(delta)) if streaming else None)
                    self.assertEqual(result["text"], "Listo")
                    self.assertEqual(deltas, ["Listo"] if streaming else [])
                    self.assertEqual([t for path, t in self.requests if path.endswith("/chat/completions")], [300])

    def test_short_timeout_is_honored_without_automatic_resend(self):
        for client_type in CLIENTS:
            for streaming in (False, True):
                with self.subTest(client=client_type, streaming=streaming):
                    self.requests.clear()
                    client = client_type(api_key="fixture", timeout=6)
                    with self.assertRaises(HermesError) as failed:
                        client.chat_completion("short", NVIDIA_DEFAULT_MODEL, MESSAGES,
                                               on_delta=(lambda *_: None) if streaming else None)
                    self.assertEqual(failed.exception.run_id, "short")
                    self.assertEqual([t for path, t in self.requests if path.endswith("/chat/completions")], [6])
                    self.assertEqual({t for _, t in self.requests}, {6})

    def test_control_requests_keep_their_own_deadlines(self):
        for client_type in CLIENTS:
            with self.subTest(client=client_type):
                self.requests.clear()
                client = client_type(api_key="fixture")
                client.verify()
                if isinstance(client, HermesClient):
                    client.start_run("check", NVIDIA_DEFAULT_MODEL, MESSAGES, {"session_key_strategy": "run"})
                    client.get_run("check")
                    client.cancel_run("check")
                    self.assertEqual({t for _, t in self.requests}, {30})
                else:
                    self.assertEqual(self.requests, [("/v1/models", 90)])
                client.timeout = 5
                self.requests.clear()
                client.verify()
                self.assertEqual({t for _, t in self.requests}, {5})
