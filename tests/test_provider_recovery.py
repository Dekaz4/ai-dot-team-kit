"""Offline fixtures for provider completion, recovery and accounting."""
from http.client import IncompleteRead
import io
import json
import socket
import unittest
from unittest.mock import patch
import urllib.error

from dotchat import providers


def packet(text="ok", reason="stop", usage=None):
    return {"id": "answer-1", "choices": [{"message": {"content": text}, "finish_reason": reason}],
            "usage": usage or {"prompt_tokens": 10, "completion_tokens": 7}}


def frame(text="", reason=None):
    return {"choices": [{"delta": {"content": text}, "finish_reason": reason}]}


def fake_response(data, streaming=False):
    if streaming:
        raw = b"".join(b"data: " + (x if isinstance(x, bytes) else json.dumps(x).encode()) + b"\n\n"
                       for x in data)
    else:
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    response = io.BytesIO(raw)
    response.headers = {"Content-Type": "text/event-stream; charset=utf-8" if streaming else "application/json"}
    return response


class ProviderRecovery(unittest.TestCase):
    def setUp(self):
        self.job = dict(provider="openai", model="gpt-5", prompt="hola", max_tokens=1500,
                        run="mock-run", stream_file="mock.stream", reasoning_effort="medium")
        self.env = {p + "_API_KEY": "test-only" for p in ("OPENAI", "OPENROUTER", "ANTHROPIC")}
        self.open = self.enterContext(patch("dotchat.providers._client")).return_value.open
        self.enterContext(patch("dotchat.providers._write_stream"))
        self.enterContext(patch("dotchat.providers.detect_ollama_models", return_value=["local"]))

    def send(self, data, *, stream=False, **job):
        self.open.reset_mock()
        self.open.return_value = fake_response(data, stream)
        return providers.request({**self.job, **job}, self.env)

    def failure(self, data, *, stream=False, **job):
        with self.assertRaises(providers.ProviderFailure) as caught:
            self.send(data, stream=stream, **job)
        self.assertEqual(self.open.call_count, 1)
        result = providers.failure_result(caught.exception)
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("text", result)
        return result

    def test_valid_stream_and_json_keep_provider_usage_once(self):
        usage = {"total_tokens": 100, "prompt_tokens": 75, "completion_tokens": 25,
                 "prompt_tokens_details": {"cached_tokens": 50}, "cost": 0.007}
        packets = [{"id": "answer-1", **frame("as")}, frame("í", "stop"),
                   {"usage": usage, "choices": []}, b"[DONE]"]
        expected = self.send(packet("así", usage=usage), stream_file=None)
        self.assertEqual(self.send(packets, stream=True), expected)
        self.assertEqual(expected["cost_usd"], 0.007)
        self.assertEqual(expected["cached_tokens"], 50)
        self.assertEqual(expected["tokens"], 100)
        self.assertEqual(self.send([frame("sí"), b"[DONE]"], stream=True)["text"], "sí")

    def test_explicit_length_is_never_a_success_even_when_content_looks_complete(self):
        for streaming, data in (
            (True, [frame('{"private":true}', "length"),
                    {"usage": {"prompt_tokens": 10, "completion_tokens": 7}}, b"[DONE]"]),
            (False, packet('{"private":true}', "length")),
            (False, packet("", "length")),
        ):
            with self.subTest(streaming=streaming):
                result = self.failure(data, stream=streaming)
                self.assertEqual(result["error_kind"], "length")
                self.assertEqual(result["tokens"], 17)
                self.assertGreater(result["cost_usd"], 0)

    def test_empty_interrupted_corrupt_and_refused_are_different(self):
        for data, expected in (
            ([frame("", "stop"), b"[DONE]"], "empty"),
            ([frame("private")], "interrupted"),
            ([frame("pri"), b'{"bad":', frame("vate", "stop"), b"[DONE]"], "interrupted"),
            ([frame("private", "content_filter"), b"[DONE]"], "unknown"),
            ([frame("private", "stop"), frame("late"), b"[DONE]"], "interrupted"),
        ):
            with self.subTest(data=data):
                self.assertEqual(self.failure(data, stream=True, provider="free")["error_kind"], expected)
        self.assertEqual(self.failure(packet("", "stop"))["error_kind"], "empty")
        self.assertEqual(self.failure(packet("private", None))["error_kind"], "interrupted")
        self.assertEqual(self.failure(b'{"private":')['error_kind'], "interrupted")
        self.assertEqual(self.failure({"choices": []})["error_kind"], "unknown")

    def test_quota_during_stream_retains_usage_and_never_falls_through(self):
        data = [frame("private"), {"error": {"status": "RESOURCE_EXHAUSTED", "message": "private"},
                                   "usage": {"total_tokens": 53, "cost": 0.02}}]
        result = self.failure(data, stream=True, provider="free")
        self.assertEqual((result["error_kind"], result["tokens"], result["cost_usd"]), ("quota", 53, 0.02))
        self.assertEqual(result["resolved_provider"], "openrouter")

    def test_partial_operational_json_keeps_receipt_and_invalidates_delivery(self):
        result = self.failure(packet('{"private":"unfinished'), phase="verify")
        self.assertEqual((result["error_kind"], result["request"], result["tokens"]),
                         ("format", "answer-1", 17))
        self.assertEqual(self.send(packet('{"text":"ok"}'), phase="execute")["text"], '{"text":"ok"}')
        self.assertEqual(self.send(packet("Conversación normal"))["text"], "Conversación normal")

    def test_compact_retry_preserves_model_and_output_ceiling(self):
        for budget in (64, 1500):
            route = providers.select_route(provider="openai", phase="execute", rejections=1,
                                           limit_output=budget)
            self.assertEqual((route["max_tokens"], route["reasoning_effort"]), (budget, "low"))
        prompt = json.dumps({"project": "demo", "agent": "Vega", "profile": "support",
                             "conversation": [], "format": "Solo JSON", "file": "test.py"})
        self.send(packet('{"text":"ok"}'), phase="execute", compact_retry=True, prompt=prompt)
        payload = json.loads(self.open.call_args.args[0].data)
        self.assertEqual((payload["model"], payload["max_completion_tokens"], payload["reasoning_effort"]),
                         ("gpt-5", 1500, "low"))
        self.assertIn("edits", payload["messages"][0]["content"])
        self.assertIn("Solo JSON", payload["messages"][0]["content"])
        sys_msgs, _ = providers.build_messages(dict(prompt=prompt, system="Consulta breve"))
        self.assertEqual(sys_msgs[0]["content"], "Consulta breve")

    def test_auto_review_uses_brief_verdict_budget_without_changing_explicit_models(self):
        opts = dict(provider="openai", phase="verify", profile="review", rejections=1)
        route = providers.select_route(**opts, limit_output=1500)
        self.assertEqual((route["primary_model"], route["reasoning_effort"], route["max_tokens"]),
                         ("gpt-6.2-astra", "low", 1500))
        route = providers.select_route(**opts, limit_output=3000)
        self.assertEqual((route["primary_model"], route["reasoning_effort"]), ("gpt-6.2-astra", "medium"))
        route = providers.select_route(**opts, limit_output=1500, requested_model="o4-mini")
        self.assertEqual(route["candidates"], ["o4-mini"])

    def test_quality_routing_uses_scope_and_compatible_openai_parameters(self):
        def route(**kwargs):
            return providers.select_route(provider="openai", **kwargs)

        analysis = route(consult_step=1, project_complexity="high", task_needs=("architecture",), limit_output=1500)
        self.assertEqual((analysis["primary_model"], analysis["max_tokens"], analysis["reasoning_effort"]),
                         ("gpt-6.2-astra", 1500, "low"))
        self.assertEqual(route(consult_step=1, finding_rule="timeout")["primary_model"], "gpt-6.2-sol")
        self.assertEqual(route(consult_step=0, candidate_count=3)["primary_model"], "gpt-6.2-sol")
        self.assertEqual(route(consult_step=1, candidate_count=3, project_risk="high",
                               finding_rule="timeout")["primary_model"], "gpt-6.2-astra")
        self.assertEqual(route(consult_step=2, candidate_count=3)["primary_model"], "gpt-6.2-sol")
        self.assertEqual(route(phase="execute", project_complexity="high", source_len=80000,
                               finding_rule="timeout")["primary_model"], "gpt-6.2-sol")
        self.assertEqual(route(phase="verify", task_needs=("identidad-y-acceso",),
                               finding_rule="timeout")["primary_model"], "gpt-6.2-astra")
        self.assertEqual(route(phase="advice", user_text="¿Qué contrato conserva esta función?")["primary_model"],
                         "gpt-6.2-sol")
        self.assertEqual(route(phase="advice", task_needs=("pagos",))["primary_model"], "gpt-6.2-astra")
        self.assertEqual(route(phase="verify", diff_len=30000)["candidates"], ["gpt-6.2-astra", "gpt-5"])
        legacy = providers.select_route(provider="anthropic", phase="verify", diff_len=3000)
        self.assertEqual(legacy["primary_model"], "claude-3-7-sonnet-latest")

        for model, effort in (("gpt-6-luna", "none"), ("gpt-6.2-sol", "low"), ("gpt-6.2-astra", "low")):
            with self.subTest(model=model):
                payload = providers._build_chat_payload("openai", model, [], 700, reasoning_effort="minimal")
                self.assertEqual(payload["max_completion_tokens"], 700)
                self.assertEqual(payload["reasoning_effort"], effort)
                self.assertNotIn("max_tokens", payload)

    def test_non_streaming_anthropic_does_not_return_truncated_tool_or_empty_text(self):
        blob = {"content": [{"type": "text", "text": "private"}], "stop_reason": "max_tokens",
                "usage": {"input_tokens": 12, "output_tokens": 5}}
        job = dict(provider="anthropic", model="claude-3-5-haiku-latest")
        result = self.failure(blob, **job)
        self.assertEqual((result["error_kind"], result["tokens"]), ("length", 17))
        self.assertEqual(self.failure(dict(blob, stop_reason="tool_use"), **job)["error_kind"], "unknown")
        self.assertEqual(self.failure(dict(blob, content=[], stop_reason="end_turn"), **job)["error_kind"], "empty")
        self.assertEqual(self.send(dict(blob, stop_reason="end_turn"), **job)["tokens"], 17)

    def test_auth_quota_and_transport_error_receipts_never_expose_raw_body(self):
        for status, kind in [(401, "auth"), (403, "auth"), (402, "quota"), (429, "quota")]:
            http_error = urllib.error.HTTPError("private", status, "private", {"Retry-After": "45"}, None)
            receipt = providers.failure_result(http_error)
            self.assertNotIn("private", str(receipt))
            self.assertEqual(receipt["error_kind"], kind)
            if kind == "quota":
                self.assertIn("45 s", receipt["error"])
            data = {"error": {"code": status, "message": "private"}}
            self.assertEqual(self.failure(data)["error_kind"], kind)
        for exc, kind in [(urllib.error.URLError(TimeoutError("private")), "timeout"),
                          (TimeoutError("private"), "timeout"),
                          (urllib.error.URLError(socket.gaierror("private")), "connection"),
                          (IncompleteRead(b"private"), "interrupted"),
                          (ValueError("private"), "unknown"), (Exception("private"), "unknown")]:
            receipt = providers.failure_result(exc)
            self.assertEqual(receipt["error_kind"], kind)
            self.assertNotIn("private", str(receipt))

    def test_404_allows_one_reserved_auto_alternative_only_before_usage(self):
        def missing(usage=None):
            body = {"error": {"code": "model_not_found"}, "usage": usage or {}}
            return urllib.error.HTTPError("private", 404, "private", {}, io.BytesIO(json.dumps(body).encode()))
        job = dict(self.job, model="o4-mini", model_candidates=["o4-mini", "gpt-5-mini", "gpt-4.1"])
        self.open.side_effect = [missing(), fake_response(packet())]
        result = providers.request(job, self.env)
        self.assertEqual(result["resolved_model"], "gpt-5-mini")
        self.assertEqual(self.open.call_count, 2)
        for payload, errors, count, exc in (
            (self.job, [missing()], 1, urllib.error.HTTPError),
            (job, [missing(), missing()], 2, urllib.error.HTTPError),
            (job, [missing({"total_tokens": 5})], 1, providers.ProviderFailure),
        ):
            self.open.reset_mock()
            self.open.side_effect = errors
            with self.assertRaises(exc):
                providers.request(payload, self.env)
            self.assertEqual(self.open.call_count, count)

    def test_timeout_or_uncertain_server_error_does_not_switch_accounts_or_models(self):
        for provider in ("free", "openai"):
            for exc in (urllib.error.URLError(TimeoutError("private")),
                        urllib.error.HTTPError("private", 503, "private", {}, None)):
                self.open.reset_mock()
                self.open.side_effect = exc
                with self.assertRaises(urllib.error.URLError):
                    providers.request(dict(self.job, provider=provider, model_candidates=["gpt-5", "gpt-4o"]),
                                      self.env)
                self.assertEqual(self.open.call_count, 1)

    def test_http_error_with_usage_or_nested_auth_is_not_retried_as_stream_setting(self):
        for payload, kind in [
            ({"error": {"details": [{"reason": "API_KEY_INVALID"}]}}, "auth"),
            ({"error": {"message": "private"}, "usage": {"total_tokens": 84, "cost": 0.03}}, "unknown"),
        ]:
            response = io.BytesIO(json.dumps(payload).encode())
            self.open.reset_mock()
            self.open.side_effect = urllib.error.HTTPError("private", 400, "private", {}, response)
            with self.assertRaises(providers.ProviderFailure) as caught:
                providers.request(self.job, self.env)
            self.assertEqual(self.open.call_count, 1)
            result = providers.failure_result(caught.exception)
            self.assertEqual(result["error_kind"], kind)
            self.assertNotIn("private", str(result))
            if "usage" in payload:
                self.assertEqual((result["tokens"], result["cost_usd"]), (84, 0.03))

    def test_socket_interrupt_keeps_the_usage_already_received(self):
        def broken_stream():
            yield b'data: {"usage":{"total_tokens":78},"choices":[]}\n'
            yield b'data: {"choices":[{"delta":{"content":"private"}}]}\n'
            raise IncompleteRead(b"private")

        with self.assertRaises(providers.ProviderFailure) as caught:
            providers._read_stream(broken_stream(), "openai", "gpt-5", None)
        result = providers.failure_result(caught.exception)
        self.assertEqual((result["error_kind"], result["tokens"]), ("interrupted", 78))
        self.assertNotIn("private", str(result))


if __name__ == "__main__":
    unittest.main()
