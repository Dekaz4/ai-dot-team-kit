from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dotchat import providers, router
from dotchat.store import StoreDB, safe


class NvidiaRoutingTests(unittest.TestCase):
    def test_routes_light_chat_routine_work_and_complex_work_by_tier(self):
        opts = {"provider": "nvidia", "paperclip_worker": True}
        self.assertEqual(router.select_route(**opts, phase="chat", user_text="Hola")["primary_model"],
                         router.NVIDIA_NANO_MODEL)
        for phase in ("discovery", "advice", "execute", "verify"):
            with self.subTest(phase=phase):
                result = router.select_route(**opts, phase=phase)
                self.assertEqual(result["primary_model"], router.NVIDIA_SUPER_MODEL)
                large = router.select_route(**opts, phase=phase, project_complexity="high")
                self.assertEqual(large["primary_model"], router.NVIDIA_DEFAULT_MODEL)
        self.assertEqual(router.master_model_for("nvidia"), "nvidia/nemotron-3-ultra-550b-a55b")
        for fixed in (router.NVIDIA_NANO_MODEL, router.NVIDIA_SUPER_MODEL, router.NVIDIA_DEFAULT_MODEL):
            route = router.select_route(**opts, phase="verify", requested_model=fixed, project_complexity="high")
            self.assertFalse(route["auto"])
            self.assertEqual(route["primary_model"], fixed)

    def test_auto_resolves_within_account_inventory_and_keeps_fixed_choices_strict(self):
        ultra, super_model = router.NVIDIA_DEFAULT_MODEL, router.NVIDIA_SUPER_MODEL
        nano, omni = router.NVIDIA_NANO_MODEL, router.NVIDIA_NANO_OMNI_MODEL
        available = [omni, ultra, "nvidia/nemotron-embed", "nvidia/nemotron-content-safety"]
        self.assertEqual(router.select_nemotron_model(available), ultra)
        self.assertEqual(router.select_nemotron_model(available, super_model), ultra)
        self.assertEqual(router.select_nemotron_model(available, nano), omni)
        self.assertEqual(router.select_nemotron_model([super_model, ultra], nano), super_model)
        self.assertEqual(router.select_nemotron_model(available, omni, automatic=False), omni)
        self.assertIsNone(router.select_nemotron_model(available, super_model, automatic=False))
        self.assertIsNone(router.select_nemotron_model(["wrong/model", ultra + ":free"]))
        for special in ("embed", "reranker", "asr", "content-safety", "reward", "base-bf16", "tokenizer"):
            self.assertFalse(router.is_nemotron_chat_model("nvidia/nemotron-instruct-" + special))
        lightning = "nvidia/nemotron-3.5-lightning-30b-a3b"
        self.assertEqual(router.select_nemotron_model([lightning], lightning, automatic=False), lightning)
        self.assertIsNone(router.select_nemotron_model([lightning + "-base-bf16", "nvidia/nemotron-unclassified"]))

    def test_models_cannot_cross_between_studio_backends(self):
        for provider, stale in (("openai", router.NVIDIA_DEFAULT_MODEL),
                                ("openrouter", router.NVIDIA_DEFAULT_MODEL),
                                ("nvidia", "gpt-6.2-sol"),
                                ("nvidia", router.NVIDIA_NANO_MODEL + ":free")):
            with self.subTest(provider=provider, stale=stale):
                result = router.select_route(provider=provider, requested_model=stale, paperclip_worker=True)
                self.assertTrue(result["auto"])
                self.assertNotEqual(result["primary_model"], stale)
                self.assertNotEqual(result["primary_model"], "auto")

    def test_provider_preference_and_vault_are_scoped_and_survive_reopen(self):
        key = "nvapi-test-nvidia-only"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = StoreDB(root)
            try:
                self.assertEqual(db.get_prefs()["nvidia_transport"], "direct")
                db.set_prefs(default_provider="nvidia")
                self.assertEqual(db.preferred_workflow_engine(), "paperclip")
                db.set_prefs(default_provider="nvidia", nvidia_transport="hermes")
                with self.assertRaises(ValueError):
                    db.set_prefs(nvidia_transport="invalid")
                db.set_api_key("nvidia", key)
                with self.assertRaises(ValueError):
                    safe(key)
                with self.assertRaises(ValueError):
                    db.set_api_key("nvidia", key, custom_url="https://elsewhere.example/v1")
            finally:
                db.close()
            db = StoreDB(root)
            try:
                self.assertEqual(db.preferred_agent_provider(), "nvidia")
                self.assertEqual(db.get_prefs()["nvidia_transport"], "hermes")
                mid = db.member("Nico", "review")
                self.assertEqual(db.members[mid]["provider"], "nvidia")
                info = next(c for c in db.list_connections() if c["id"] == "nvidia")
                self.assertTrue(info["configured"])
                self.assertFalse(info["custom_url_supported"])
                self.assertNotIn(key, str(info))
                self.assertEqual(db.build_provider_env({"provider": "nvidia"})["NVIDIA_API_KEY"], key)
                self.assertNotIn("NVIDIA_API_KEY", db.build_provider_env({"provider": "openai"}))
            finally:
                db.close()

    def test_legacy_worker_uses_nvidia_url_and_nvidia_credential(self):
        job = dict(provider="nvidia", model=router.NVIDIA_NANO_MODEL, max_tokens=128, run="trial", prompt="Hola")
        with patch.object(providers, "_call_openai_compat", return_value={"text": "Hola"}) as call:
            providers.request(job, {"NVIDIA_API_KEY": "sentinel", "OPENAI_API_KEY": "unrelated",
                                    "DOTCHAT_CUSTOM_URL": "https://elsewhere.example/v1"})
            self.assertEqual(call.call_args.args[:3],
                             (router.NVIDIA_BASE_URL + "/chat/completions", "sentinel", router.NVIDIA_NANO_MODEL))
            call.reset_mock()
            with self.assertRaises(providers.ProviderFailure):
                providers.request({**job, "model": "openrouter/free"}, {"NVIDIA_API_KEY": "sentinel"})
            call.assert_not_called()

    def test_worker_with_auto_resolves_an_available_model_before_generation(self):
        job = dict(provider="nvidia", model="auto", model_candidates=[router.NVIDIA_SUPER_MODEL],
                   max_tokens=128, run="trial", prompt="Hola")
        with patch("dotchat.nvidia.NvidiaNemotronClient.models", return_value=[router.NVIDIA_DEFAULT_MODEL]), \
                patch.object(providers, "_call_openai_compat", return_value={"text": "Hola"}) as call:
            providers.request(job, {"NVIDIA_API_KEY": "fixture-worker"})
        self.assertEqual(call.call_args.args[2], router.NVIDIA_DEFAULT_MODEL)
