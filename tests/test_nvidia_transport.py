import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from dotchat.hermes import HermesError
from dotchat.nvidia import NVIDIA_BASE_URL, NVIDIA_DEFAULT_MODEL, NVIDIA_NANO_MODEL, NvidiaNemotronClient


class NvidiaResponse(io.BytesIO):
    def __init__(self, content, status=200, *, stream=False):
        super().__init__(content.encode() if stream else json.dumps(content).encode())
        self.status = status
        self.headers = {"Content-Type": "text/event-stream" if stream else "application/json"}


class NvidiaTransportTests(unittest.TestCase):
    def setUp(self):
        self.open = self.enterContext(patch("dotchat.nvidia._opener")).return_value.open
        self.client = NvidiaNemotronClient("fixture")
        self.messages = [{"role": "user", "content": "Revisa este fragmento."}]

    def test_verify_reads_direct_catalog_without_generating(self):
        self.open.return_value = NvidiaResponse({"data": [
            {"id": NVIDIA_DEFAULT_MODEL}, {"id": "other/provider"}, {"id": NVIDIA_NANO_MODEL + ":free"},
        ]})
        result = self.client.verify()
        self.assertTrue(result["ok"])
        self.assertEqual(result["models"], [NVIDIA_DEFAULT_MODEL])
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, NVIDIA_BASE_URL + "/models")
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer fixture")
        self.open.assert_called_once()

    def test_room_turn_uses_nvidia_model_and_records_actual_usage(self):
        self.open.return_value = NvidiaResponse({
            "model": NVIDIA_NANO_MODEL,
            "choices": [{"message": {"content": "Resultado", "reasoning_content": "interno"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 20},
        })
        result = self.client.start_run(
            "turno-prueba", NVIDIA_NANO_MODEL, self.messages, {"session_key_strategy": "run"},
            reasoning_effort="low", max_tokens=425, idempotency_key="fijo",
        )
        request = self.open.call_args.args[0]
        self.assertEqual(request.full_url, NVIDIA_BASE_URL + "/chat/completions")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Idempotency-key"), "fijo")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], NVIDIA_NANO_MODEL)
        self.assertEqual(payload["max_tokens"], 425)
        self.assertEqual(payload["messages"], self.messages)
        self.assertFalse(payload["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(result["text"], "Resultado")
        self.assertNotIn("interno", str(result))
        self.assertEqual(result["usage"], {"prompt_tokens": 40, "completion_tokens": 20})
        self.assertEqual(self.client.get_run("turno-prueba"), result)
        self.assertEqual(self.client.chat_completion("turno-prueba", NVIDIA_NANO_MODEL, self.messages), result)
        self.open.assert_called_once()

    def test_wrong_provider_and_missing_key_never_send(self):
        for endpoint in ("https://openrouter.ai/api/v1", "https://api.openai.com/v1",
                         "https://integrate.api.nvidia.com.ejemplo.com/v1"):
            with self.subTest(endpoint=endpoint), self.assertRaises(HermesError):
                NvidiaNemotronClient("fixture", endpoint)
        with self.assertRaises(HermesError):
            self.client.chat_completion("sample", NVIDIA_DEFAULT_MODEL + ":free", self.messages)
        with self.assertRaises(HermesError) as failed:
            NvidiaNemotronClient().models()
        self.assertEqual(failed.exception.kind, "auth")
        self.open.assert_not_called()

    def test_authenticated_catalog_propagates_errors_and_validates_requested_model(self):
        self.open.side_effect = urllib.error.HTTPError(NVIDIA_BASE_URL, 401, "no", {}, None)
        with self.assertRaises(HermesError) as failed:
            self.client.verify()
        self.assertEqual(failed.exception.kind, "auth")
        self.open.side_effect = None
        self.open.return_value = NvidiaResponse({"data": [{"id": NVIDIA_NANO_MODEL}]})
        with self.assertRaises(HermesError) as failed:
            self.client.verify(required_model=NVIDIA_DEFAULT_MODEL)
        self.assertEqual(failed.exception.kind, "invalid")

    def test_cooldown_and_transport_uncertainty_never_retry_inference(self):
        for error, kind in [
                (urllib.error.HTTPError(NVIDIA_BASE_URL, 429, "busy", {"Retry-After": "42"}, None), "quota"),
                (TimeoutError(), "connection")]:
            with self.subTest(kind=kind):
                self.open.reset_mock()
                self.open.side_effect = error
                with self.assertRaises(HermesError) as failed:
                    self.client.chat_completion("turno-prueba", NVIDIA_DEFAULT_MODEL, self.messages)
                self.assertEqual(failed.exception.kind, kind)
                if kind == "quota":
                    self.assertEqual(failed.exception.retry_after, 42)
                self.open.assert_called_once()

    def test_stream_requires_finish_and_hides_internal_reasoning(self):
        event = 'data: {"choices":[{"delta":{"reasoning_content":"oculto"}}]}\n\n'
        event += 'data: {"choices":[{"delta":{"content":"visible"}}]}\n\n'
        self.open.return_value = NvidiaResponse(event, stream=True)
        deltas = []
        with self.assertRaises(HermesError) as cut:
            self.client.chat_completion("cortado", NVIDIA_NANO_MODEL, self.messages,
                                        on_delta=lambda part, full: deltas.append(full))
        self.assertEqual(cut.exception.kind, "truncated")
        self.assertEqual(deltas, ["visible"])
        with self.assertRaises(HermesError):
            self.client.get_run("cortado")
        self.open.return_value = NvidiaResponse(event + 'data: {"choices":[{"finish_reason":"length"}]}\n\ndata: [DONE]\n', stream=True)
        completed = self.client.chat_completion("completo", NVIDIA_NANO_MODEL, self.messages, on_delta=lambda *_: None)
        self.assertEqual((completed["finish_reason"], completed["text"]), ("length", "visible"))

    def test_accepted_without_completion_preserves_uncertainty(self):
        self.open.return_value = NvidiaResponse({}, status=202)
        with self.assertRaises(HermesError) as pending:
            self.client.chat_completion("pendiente", NVIDIA_DEFAULT_MODEL, self.messages)
        self.assertEqual(pending.exception.kind, "uncertain")
        self.open.assert_called_once()
