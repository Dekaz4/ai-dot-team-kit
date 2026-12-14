"""Catalogues may advertise a retired deployment and Hermes may relay HTTP 410 as chat text."""
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from dotchat import hermes, nvidia, paperclip_engine as engine, router
from tests import test_studio_first_milestone as fixture


SUPER = router.NVIDIA_SUPER_MODEL
ULTRA = router.NVIDIA_DEFAULT_MODEL
NANO = router.NVIDIA_NANO_MODEL
WRAPPED = ('NVIDIA NIM rejected this request as malformed, so the model did not answer.\n\n'
           'Provider said: HTTP 410: {"title":"Gone","status":410,"detail":"synthetic private detail"}')


class RetirementTests(unittest.TestCase):
    def setUp(self):
        self.client = hermes.NvidiaHermesClient(api_key="synthetic")
        self.enterContext(patch.object(self.client, "models", return_value=[SUPER, ULTRA, NANO]))

    def test_auto_workers_with_saved_super_and_the_product_consultant_use_ultra(self):
        for profile, phase in (("review", "verify"), ("software", "execute"), ("product", "advice")):
            actor = {"model": SUPER, "requested_model": "auto", "profile_id": profile}
            route = router.select_route(provider="nvidia", profile=actor["profile_id"], phase=phase,
                                        requested_model=actor["requested_model"], paperclip_worker=True)
            selected = engine.resolve_worker_route(self.client, route)
            self.assertEqual(selected["primary_model"], ULTRA)
            self.assertEqual(self.client.resolve_model(actor["model"], automatic=True), ULTRA)
        self.assertEqual(self.client.resolve_model(NANO, automatic=False), NANO)
        self.assertEqual(self.client.resolve_model(ULTRA, automatic=False), ULTRA)
        self.assertIsNone(router.select_nemotron_model([SUPER], SUPER))
        self.assertEqual(router.select_nemotron_model([SUPER, NANO], SUPER), NANO)

    def test_explicit_super_is_not_resubmitted_or_silently_replaced(self):
        for client in (self.client, nvidia.NvidiaNemotronClient(api_key="synthetic")):
            with patch.object(client, "models", return_value=[SUPER, ULTRA]), \
                    self.assertRaises(hermes.HermesError) as caught:
                client.resolve_model(SUPER, automatic=False)
            self.assertEqual((caught.exception.kind, caught.exception.status), ("model_retired", 410))
            self.assertIn(SUPER, str(caught.exception))

    def test_chat_and_run_wrappers_cannot_be_mistaken_for_a_plan(self):
        for call in (
            lambda: self.client._normalize_chat_response(
                {"choices": [{"message": {"content": WRAPPED}}]}, "r", ULTRA),
            lambda: self.client._normalize_run_response(
                {"status": "completed", "output": WRAPPED}, "r", ULTRA),
            lambda: self.client._normalize_run_response({"error": {"status": 410}}, "r", ULTRA),
        ):
            with self.assertRaises(hermes.HermesError) as caught:
                call()
            self.assertEqual(caught.exception.kind, "model_retired")
            self.assertNotIn("synthetic private detail", str(caught.exception))
        ordinary = '{"title":"Comprobar el significado del error HTTP 410"}'
        result = self.client._normalize_chat_response({"choices": [{"message": {"content": ordinary}}]}, "r", ULTRA)
        self.assertEqual(result["text"], ordinary)

    def test_stream_error_is_redacted_and_not_displayed_as_an_agent_answer(self):
        stream = io.BytesIO(('data: ' + json.dumps({"model": ULTRA, "choices": [
            {"delta": {"content": WRAPPED}, "finish_reason": "stop"}]}) + '\n\ndata: [DONE]\n').encode())
        stream.headers = {"Content-Type": "text/event-stream"}
        fragments = []
        with patch("dotchat.hermes._opener") as opener, self.assertRaises(hermes.HermesError) as caught:
            opener.return_value.open.return_value = stream
            self.client._stream_chat_completion({"model": ULTRA}, run_id="turn", fallback_model=ULTRA,
                                                idempotency_key="turn", on_delta=lambda *args: fragments.append(args))
        self.assertFalse(fragments)
        self.assertEqual(caught.exception.kind, "model_retired")

    def test_direct_410_excludes_that_deployment_on_next_turn(self):
        client = nvidia.NvidiaNemotronClient(api_key="retired-fixture")
        with patch("dotchat.nvidia._CATALOGS", {}), patch("dotchat.nvidia._REJECTED_MODELS", {}), \
                patch("dotchat.nvidia._opener") as opener:
            opener.return_value.open.side_effect = HTTPError("https://unused.invalid", 410, "", {}, io.BytesIO())
            with self.assertRaises(hermes.HermesError) as caught:
                client.chat_completion("r", NANO, [])
            self.assertEqual(caught.exception.kind, "model_retired")
            with patch.object(client, "_open", return_value=io.BytesIO(
                    json.dumps({"data": [{"id": item} for item in (SUPER, NANO, ULTRA)]}).encode())):
                self.assertEqual(client.resolve_model(NANO), ULTRA)


class HandoffTests(unittest.TestCase):
    setUp = fixture.FirstProductTests.setUp
    stub = fixture.FirstProductTests.stub
    answer = fixture.FirstProductTests.answer
    create = fixture.FirstProductTests.create
    start = fixture.FirstProductTests.start

    def test_retirement_on_either_specialist_turn_is_actionable(self):
        self.create()
        failure = hermes.retired_nvidia_model(SUPER)
        for step in (0, 1):
            self.hermes.chat_completion.side_effect = [dict(text=json.dumps(self.plan), state="completed")] * step + [failure]
            result = self.start("request-" + str(step))
            self.assertEqual(result["action"], "handoff_pending")
            self.assertIn("HTTP 410", result["text"])
            self.assertIn("Auto", result["text"])
            self.paperclip.create_issue.assert_not_called()
