"""Reproduce the installed Hermes API contract without a model, keys or system daemons."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dotchat import hermes, local_services, opencode_executor, paperclip, store, ui


NATIVE_CAPS = {
    "object": "hermes.api_server.capabilities", "platform": "hermes-agent",
    "runtime": {"mode": "server_agent", "tool_execution": "server"},
    "endpoints": {"toolsets": {"method": "GET", "path": "/v1/toolsets"}},
}


class StudioMotors(unittest.TestCase):
    def setUp(self):
        private = "synthetic-secret"
        self.room = SimpleNamespace(
            d={"paperclip": {"llm_provider": "openai", "base_url": "http://127.0.0.1:3101",
                             "hermes_url": "http://127.0.0.1:8643"}, "opencode": {"binary_path": "test-bin"}},
            engine=lambda: "paperclip", store=SimpleNamespace(get_api_key=lambda svc, name: (private, "", None)))
        self.replies = {
            "/health": {"status": "ok", "version": "0.23.6"},
            "/v1/capabilities": NATIVE_CAPS,
            "/v1/models": {"data": [{"id": "test-model"}]},
            "/v1/toolsets": {"platform": "api_server", "data": [{"enabled": False, "name": "terminal"}]},
        }
        self.requests = []

        def request(client, method, path, *args, **kwargs):
            self.requests.append((client.base_url, method, path))
            if path == "/api/health":
                return {"status": "ok", "version": "2026.1202.0"}
            reply = self.replies[path]
            if isinstance(reply, Exception):
                raise reply
            return reply

        for cls in (hermes.HermesClient, paperclip.PaperclipClient):
            self.enterContext(patch.object(cls, "_request_json", request))
        self.oc = self.enterContext(patch.object(opencode_executor, "health",
                                    return_value={"ok": True, "detail": "OpenCode 1.19.6 disponible en este equipo."}))

    def test_diagnostics_use_room_endpoints_and_only_read_metadata(self):
        result = local_services.studio_health(self.room)
        self.assertEqual({name: row["version"] for name, row in result.items()},
                         {"opencode": "1.19.6", "hermes": "0.23.6", "paperclip": "2026.1202.0"})
        self.assertTrue(all(item["ok"] for item in result.values()))
        self.oc.assert_called_once_with("test-bin")
        self.assertTrue(all(method == "GET" for url, method, path in self.requests))
        self.assertIn(("http://127.0.0.1:3101", "GET", "/api/health"), self.requests)
        self.assertIn(("http://127.0.0.1:8643", "GET", "/v1/toolsets"), self.requests)
        self.assertNotIn("synthetic-secret", json.dumps(result))

    def test_unavailable_hermes_reports_the_pending_phases_and_preserves_other_results(self):
        self.replies["/health"] = hermes.HermesError("connection", "synthetic-secret")
        result = local_services.studio_health(self.room)
        self.assertFalse(result["hermes"]["ok"])
        self.assertIn("revisión", result["hermes"]["detail"])
        self.assertTrue(result["paperclip"]["ok"] and result["opencode"]["ok"])
        self.assertNotIn("synthetic-secret", json.dumps(result))

    def test_available_gateway_without_models_does_not_pass(self):
        self.replies["/v1/models"] = {"data": []}
        self.assertFalse(local_services.studio_health(self.room)["hermes"]["ok"])

    def test_conflicting_local_profiles_are_reported_before_inference(self):
        self.room.d.update(paperclip={"llm_provider": "openai"}, opencode={"enabled": True, "use_hermes": True})
        other = SimpleNamespace(d={"paperclip": {"llm_provider": "nvidia"}, "opencode": self.room.d["opencode"]},
                                engine=self.room.engine, store=self.room.store)
        self.room.store.rooms = {"one": self.room, "two": other}
        report = local_services.studio_health(self.room)
        self.assertFalse(report["hermes"]["ok"])
        self.assertIn("8642", report["hermes"]["detail"])
        self.assertEqual(len(self.requests), 1)

    def test_server_tools_block_both_execution_paths_before_the_first_post(self):
        client = hermes.HermesClient()
        self.replies["/v1/toolsets"]["data"][0]["enabled"] = True
        self.assertFalse(local_services.studio_health(self.room)["hermes"]["ok"])
        for call in (client.verify,
                     lambda: client.start_run("turn-1", "test-model", [], hermes.profile_policy("review", "verify")),
                     lambda: client.chat_completion("chat-1", "test-model", [])):
            with self.assertRaises(hermes.HermesError) as caught:
                call()
            self.assertEqual(caught.exception.kind, "permission")
        self.assertTrue(all(method == "GET" for url, method, path in self.requests))

    def test_unknown_tool_inventory_or_untrusted_url_cannot_authorize_a_turn(self):
        self.replies["/v1/toolsets"]["data"] = [{}]
        self.assertFalse(local_services.studio_health(self.room)["hermes"]["ok"])
        self.replies["/v1/capabilities"] = dict(NATIVE_CAPS, endpoints={
            "toolsets": {"method": "GET", "path": "https://example.invalid/keys"}})
        self.assertFalse(local_services.studio_health(self.room)["hermes"]["ok"])

    def test_receipt_is_bound_to_the_remote_run_and_keeps_native_usage(self):
        client = hermes.HermesClient()
        self.replies["/v1/runs"] = {"status": "started", "run_id": "remote-1"}
        response = client.start_run("turn-1", "test-model", [], hermes.profile_policy("review", "verify"))
        self.assertEqual((response["state"], response["run_id"]), ("running", "remote-1"))
        receipt = self.replies["/v1/runs/remote-1"] = {
            "status": "completed", "run_id": "remote-1", "output": "aprobado",
            "usage": {"input_tokens": 125, "output_tokens": 20, "total_tokens": 145,
                      "cache_read_tokens": 35, "actual_cost_usd": 0.001},
        }
        data = client.get_run("remote-1")
        self.assertEqual(data["text"], "aprobado")
        self.assertEqual(data["usage"]["cached_tokens"], 35)
        self.assertEqual(data["usage"]["total_tokens"], 145)
        self.assertEqual(data["usage"]["cost_usd"], 0.001)
        receipt["partial"] = True
        self.assertEqual(client.get_run("remote-1")["finish_reason"], "truncated")
        receipt["run_id"] = "remote-2"
        with self.assertRaises(hermes.HermesError):
            client.get_run("remote-1")


class StudioProfile(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.profile = self.root / "studio"
        self.logs = self.root / "logs"
        self.enterContext(patch.dict(local_services._STARTING, clear=True))
        self.enterContext(patch.object(local_services, "find_hermes", return_value=str(self.root / "bin" / "hermes")))
        self.open_port = self.enterContext(patch.object(local_services, "_port_open", return_value=False))
        self.launch = self.enterContext(patch.object(local_services.subprocess, "Popen"))
        self.launch.return_value.poll.return_value = None

    def start(self, key="local-secret"):
        return local_services.ensure_local_services(paperclip_url="", log_dir=self.logs, studio_profile=self.profile,
                                                    hermes_api_key=key, nvidia_api_key="model-secret")

    def test_profile_is_noninteractive_and_secrets_exist_only_in_the_child_environment(self):
        with patch.dict(os.environ, {"OTHER_SECRET": "hidden", "NVIDIA_API_KEY": "inherited", "HERMES_HOME": "old"}):
            self.assertEqual(self.start(), ["hermes"])
            self.assertEqual(self.start(), [])
            self.assertEqual(os.environ["HERMES_HOME"], "old")
        self.launch.assert_called_once()
        options = self.launch.call_args.kwargs
        self.assertEqual(options["cwd"], self.profile)
        child = options["env"]
        self.assertEqual(child["HERMES_HOME"], str(self.profile))
        self.assertEqual(child["API_SERVER_HOST"], "127.0.0.1")
        self.assertEqual(child["API_SERVER_KEY"], "local-secret")
        self.assertEqual(child["NVIDIA_API_KEY"], "model-secret")
        self.assertNotIn("OTHER_SECRET", child)
        config = json.loads((self.profile / "config.yaml").read_text(encoding="utf-8"))
        self.assertEqual(config["platform_toolsets"]["api_server"], [])
        self.assertFalse(any(config["memory"].values()))
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"secret", path.read_bytes())
        self.assertNotIn("secret", str(self.launch.call_args.args))

    def test_does_not_replace_a_running_daemon_or_an_unrelated_profile(self):
        self.open_port.return_value = True
        self.assertEqual(self.start(), [])
        self.assertFalse(self.profile.exists())
        self.open_port.return_value = False
        self.assertEqual(self.start(key=""), [])
        self.profile.mkdir()
        settings = self.profile / "config.yaml"
        settings.write_text("custom: true", encoding="utf-8")
        self.assertEqual(self.start(), [])
        self.assertEqual(settings.read_text(encoding="utf-8"), "custom: true")
        self.launch.assert_not_called()

    def test_provider_keys_do_not_mix(self):
        with self.assertRaises(ValueError):
            local_services._studio_environment(self.profile, "local-secret", "nvidia", "openai")
        with self.assertRaises(ValueError):
            local_services._studio_environment(self.profile, "local-secret", "", "")
        with patch.dict(os.environ, {"NVIDIA_API_KEY": "unrelated"}):
            env = local_services._studio_environment(self.profile, "local-secret", "", "openai")
        self.assertNotIn("NVIDIA_API_KEY", env)
        self.assertEqual(env["OPENAI_API_KEY"], "openai")

    def test_headless_start_reads_only_the_credentials_for_the_selected_profile(self):
        db = store.StoreDB(self.root)
        self.addCleanup(db.close)
        data = {"engine": "paperclip", "opencode": {"enabled": True, "use_hermes": True},
                "paperclip": {"llm_provider": "nvidia"}}
        with db.db:
            db.db.execute("insert into rooms (id,repo,data) values (?,?,?)", ("room", "demo", json.dumps(data)))
        with patch.object(store, "_read_api_key", side_effect=lambda db, name, alias: (name + "-test", "", None)) as get_key, \
                patch.object(local_services, "ensure_local_services") as start:
            self.assertEqual(ui.main(["--services-only", "--data", str(self.root)]), 0)
        self.assertEqual([call.args[1] for call in get_key.call_args_list], ["nvidia", "hermes"])
        start.assert_called_once_with(log_dir=self.logs.parent / "services", studio_profile=self.root / "services" / "studio-hermes",
                                      nvidia_api_key="nvidia-test", hermes_api_key="hermes-test")

    @unittest.skipUnless(os.name == "nt", "Windows managed installation")
    def test_windows_uses_only_the_installs_committed_virtual_environment(self):
        binary = self.root / "bin" / "hermes.exe"
        source = self.root / "hermes-agent"
        install = self.root / "installs" / "managed"
        venv = install / "environments" / "selected" / "venv"
        interpreter = venv / "Scripts" / "python.exe"
        for path in (source / "install-stamp.json", install / "inputs" / ".project-root", interpreter,
                     venv.parent / "workspace" / "hermes_cli" / "main.py"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        (install / "inputs" / ".project-root").write_text(str(source), encoding="utf-8")
        for dest, expected in ((venv, interpreter), (self.root / "untrusted", binary)):
            (install / "facts.json").write_text(
                json.dumps({"packages": {"venv": {"environment": str(dest)}}}), encoding="utf-8")
            command = local_services._studio_gateway_command(str(binary))
            self.assertEqual(Path(command[0]), expected)
