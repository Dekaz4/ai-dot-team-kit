"""Exercise the Studio buttons against the desktop HTTP API and a temporary store."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from dotchat import paperclip_engine, webapp
from dotchat.nvidia import NVIDIA_BASE_URL, NVIDIA_DEFAULT_MODEL
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import _init_git_repo


class NvidiaStudioActivationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"NVIDIA_API_KEY": "", "HERMES_API_KEY": "fixture-gateway",
                                                 "OPENROUTER_API_KEY": "fixture-openrouter"}))
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        repo = tmp / "repo"
        _init_git_repo(repo)
        self.db = StoreDB(tmp / "private")
        self.addCleanup(self.db.close)
        self.room = self.db.register_or_adopt(repo, engine="paperclip", attach_starter_team=False)
        self.member = self.db.member("Valeria", "backend", "openai", "DEFAULT", "auto")
        self.room.attach(self.member)
        self.enterContext(patch.object(webapp.ChatBackend, "_maybe_autostart_services"))
        self.enterContext(patch.object(webapp.ChatBackend, "_drive_paperclip_async"))
        self.backend = webapp.ChatBackend(self.db, auto_shutdown=False)
        self.server = self.enterContext(webapp._DesktopHTTPServer(
            ("127.0.0.1", 0), webapp.make_handler(self.backend, lambda _: "")))
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def post(self, path, body, expected_status=200):
        conn = HTTPConnection(*self.server.server_address, timeout=15)
        try:
            conn.request("POST", path, json.dumps(body).encode(), {
                "Content-Type": "application/json", "X-DotChat-Token": self.backend.token,
            })
            response = conn.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, expected_status, payload.get("error"))
            return payload
        finally:
            conn.close()

    def activate(self, provider, transport=None, expected_status=200):
        body = {"provider": provider, "model": "auto"}
        if transport:
            body["nvidia_transport"] = transport
        return self.post("/api/agents/apply-all", body, expected_status)

    def test_direct_requires_key_then_applies_globally_and_switches_back(self):
        original_prefs = self.db.get_prefs()
        before_room = paperclip_engine.room_llm_provider(self.room)
        original_member = dict(self.db.members[self.member])
        error = self.activate("nvidia", "direct", 400)
        self.assertIn("NVIDIA", error["error"])
        self.assertEqual(self.db.get_prefs(), original_prefs)
        self.assertEqual(paperclip_engine.room_llm_provider(self.room), before_room)
        self.assertEqual(self.db.members[self.member], original_member)

        with patch.dict(os.environ, {"NVIDIA_API_KEY": "fixture-direct"}):
            enabled = self.activate("nvidia", "direct")
            self.assertEqual(enabled["active_mode"], "nvidia")
            self.assertEqual(enabled["updated_rooms"], 1)
            self.assertEqual(enabled["prefs"]["nvidia_transport"], "direct")
            self.assertEqual(enabled["prefs"]["default_provider"], "nvidia")
            self.assertEqual(self.db.members[self.member]["provider"], "nvidia")
            self.assertEqual(self.db.members[self.member]["model"], "auto")
            self.assertEqual(paperclip_engine.room_master_model(self.room), NVIDIA_DEFAULT_MODEL)
            self.assertEqual(self.room.d["paperclip"]["pending_provider_sync"],
                             {"provider": "nvidia", "requested_model": "auto"})

            restored = self.activate("openrouter")
            self.assertEqual(restored["active_mode"], "openrouter")
            self.assertEqual(restored["prefs"]["default_provider"], "openrouter")
            self.assertEqual(self.db.members[self.member]["provider"], "openrouter")
            self.assertEqual(paperclip_engine.room_llm_provider(self.room), "openrouter")
            self.assertEqual(self.db.get_api_key("nvidia")[0], "fixture-direct")

    def test_gateway_uses_its_own_credentials_without_direct_key(self):
        enabled = self.activate("nvidia", "hermes")
        self.assertEqual(enabled["active_mode"], "nvidia")
        self.assertEqual(enabled["prefs"]["nvidia_transport"], "hermes")
        self.assertEqual(self.db.get_api_key("nvidia")[0], "")
        self.assertEqual(self.db.members[self.member]["provider"], "nvidia")
        self.assertEqual(paperclip_engine.room_master_model(self.room), NVIDIA_DEFAULT_MODEL)

        with patch.object(webapp.NvidiaHermesClient, "verify", autospec=True,
                          return_value={"models": [NVIDIA_DEFAULT_MODEL], "selected_model": NVIDIA_DEFAULT_MODEL}) as verify, patch(
                "dotchat.nvidia._opener", side_effect=AssertionError("unexpected NVIDIA request")
        ), patch("dotchat.hermes._opener", side_effect=AssertionError("unexpected Hermes request")):
            result = self.post("/api/connections/test", {"provider": "nvidia", "nvidia_transport": "hermes",
                                                        "api_key": "fixture-direct-typed", "model": NVIDIA_DEFAULT_MODEL})
            self.assertTrue(result["ok"])
            self.assertEqual(result["selected_model"], NVIDIA_DEFAULT_MODEL)
            self.assertIn(f"Modelo solicitado: {NVIDIA_DEFAULT_MODEL}", result["detail"])
            verify.assert_called_once()
            gateway = verify.call_args.args[0]
            self.assertEqual(gateway.base_url, self.room.d["paperclip"]["hermes_url"])
            self.assertEqual(gateway.api_key, "fixture-gateway")
            self.assertEqual(verify.call_args.kwargs["required_model"], NVIDIA_DEFAULT_MODEL)

    def test_direct_connection_test_honours_the_unsaved_key(self):
        with patch.dict(os.environ, {"NVIDIA_API_KEY": "fixture-stored"}), patch.object(
                webapp.NvidiaNemotronClient, "verify", autospec=True,
                return_value={"models": [NVIDIA_DEFAULT_MODEL], "selected_model": NVIDIA_DEFAULT_MODEL}
        ) as verify, patch("dotchat.nvidia._opener", side_effect=AssertionError("unexpected NVIDIA request")):
            result = self.post("/api/connections/test", {"provider": "nvidia", "nvidia_transport": "direct",
                                                       "api_key": "fixture-typed"})
            self.assertTrue(result["ok"])
            self.assertEqual(result["models"], [NVIDIA_DEFAULT_MODEL])
            self.assertIsNone(verify.call_args.kwargs["required_model"])
            self.assertIn(f"Selección automática: {NVIDIA_DEFAULT_MODEL}", result["detail"])
            verify.assert_called_once()
            direct = verify.call_args.args[0]
            self.assertEqual(direct.base_url, NVIDIA_BASE_URL)
            self.assertEqual(direct.api_key, "fixture-typed")
            self.assertEqual(self.db.get_api_key("nvidia")[0], "fixture-stored")
