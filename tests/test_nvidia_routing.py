from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dotchat import providers, router
from dotchat.store import StoreDB, safe


class NvidiaRoutingTests(unittest.TestCase):
    def test_selects_nano_for_chat_and_super_for_technical_work(self):
        opts = {"provider": "nvidia", "paperclip_worker": True}
        self.assertEqual(router.select_route(**opts, phase="chat", user_text="Hola")["primary_model"],
                         router.NVIDIA_NANO_MODEL)
        for phase in ("discovery", "advice", "execute", "verify"):
            with self.subTest(phase=phase):
                result = router.select_route(**opts, phase=phase)
                self.assertEqual(result["primary_model"], router.NVIDIA_DEFAULT_MODEL)
        self.assertEqual(router.master_model_for("nvidia"), router.NVIDIA_DEFAULT_MODEL)
        self.assertEqual(router.select_route(**opts, phase="verify", requested_model=router.NVIDIA_NANO_MODEL)
                         ["primary_model"], router.NVIDIA_NANO_MODEL)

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
