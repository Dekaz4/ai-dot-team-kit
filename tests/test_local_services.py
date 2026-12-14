"""Verify local daemon startup without running Node, Hermes, or any network service."""
import errno
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from dotchat import local_services, opencode_executor, opencode_settings, paperclip_engine, store, ui, webapp
from dotchat.nvidia import NvidiaNemotronClient
from dotchat.router import NVIDIA_DEFAULT_MODEL
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import _init_git_repo


class LocalServiceStartup(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name).resolve()
        self.log_dir = self.home / "service logs"
        self.local_app = self.home / "AppData" / "Local"
        self.config = self.home / ".paperclip" / "instances" / "default" / "config.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({
            "server": {"host": "127.0.0.1", "port": 3100, "bind": "loopback"}
        }), encoding="utf-8")
        self.node = self.home / ("node.exe" if os.name == "nt" else "node")
        self.hermes = self.local_app / "hermes" / "bin" / ("hermes.exe" if os.name == "nt" else "hermes")
        self.node.touch()
        self.hermes.parent.mkdir(parents=True)
        self.hermes.touch()
        self.cli_entry = self.make_package("known-install")
        self.stack_patch(patch.object(Path, "home", return_value=self.home))
        self.stack_patch(patch.dict(os.environ, {"LOCALAPPDATA": str(self.local_app)}))
        self.stack_patch(patch.object(local_services.shutil, "which", side_effect=self.find_binary))
        self.stack_patch(patch.dict(local_services._STARTING, clear=True))

    def stack_patch(self, patcher):
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def find_binary(self, name):
        return {
            "node": str(self.node), "node.exe": str(self.node),
            "hermes": str(self.hermes), "hermes.exe": str(self.hermes),
        }.get(name)

    def make_package(self, cache_entry, *, name="paperclipai", version="2026.1202.0"):
        cache = (self.local_app / "npm-cache" if os.name == "nt" else self.home / ".npm")
        package = cache / "_npx" / cache_entry / "node_modules" / "paperclipai"
        entry = package / "dist" / "index.js"
        entry.parent.mkdir(parents=True)
        entry.touch()
        (package / "package.json").write_text(json.dumps({
            "name": name, "version": version, "bin": {"paperclipai": "./dist/index.js"},
            "repository": {"url": "https://github.com/paperclipai/paperclip"},
        }), encoding="utf-8")
        return entry

    def test_runs_cached_paperclip_directly_using_the_existing_instance(self):
        argv = local_services.paperclip_command(self.home)
        self.assertIsNotNone(argv)
        self.assertEqual(list(map(Path, argv[:2])), [self.node, self.cli_entry])
        self.assertEqual(argv[2], "run")
        self.assertEqual(Path(argv[argv.index("--config") + 1]), self.config)
        self.assertIn("--no-repair", argv)

    def test_does_not_run_an_unrelated_package_or_bootstrap_without_config(self):
        self.cli_entry.unlink()
        self.make_package("invalid-install", name="not-paperclipai")
        self.assertIsNone(local_services.paperclip_command(self.home))
        self.config.unlink()
        self.make_package("second-install")
        self.assertIsNone(local_services.paperclip_command(self.home))

    def test_services_start_with_hidden_windows_and_separate_logs(self):
        started = {}

        def capture(argv, **kwargs):
            name = "paperclip" if Path(argv[0]) == self.node else "hermes"
            started[name] = (argv, Path(kwargs["stdout"].name))
            self.assertEqual(kwargs["stderr"], subprocess.STDOUT)
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            self.assertFalse(kwargs.get("shell", False))
            if os.name == "nt":
                self.assertTrue(kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
                self.assertFalse(kwargs["creationflags"] & subprocess.DETACHED_PROCESS)
            kwargs["stdout"].write(b"mock service output\n")
            return Mock(poll=Mock(return_value=None))

        with patch.object(local_services, "_port_open", return_value=False), \
                patch.object(local_services.subprocess, "Popen", side_effect=capture):
            result = local_services.ensure_local_services(log_dir=self.log_dir)
            self.assertEqual(local_services.ensure_local_services(log_dir=self.log_dir), [])
        self.assertCountEqual(result, ["paperclip", "hermes"])
        self.assertEqual(started["paperclip"][0], local_services.paperclip_command(self.home))
        self.assertEqual(started["hermes"][0][:3], [str(self.hermes), "gateway", "run"])
        self.assertNotIn("--replace", started["hermes"][0])
        for name, (_, log) in started.items():
            self.assertEqual(log, self.log_dir / f"{name}.log")
            self.assertIn(b"mock service output", log.read_bytes())

    def test_nvidia_key_is_only_in_new_local_hermes_environment(self):
        stored = "test-nvidia-stored"
        inherited = "test-nvidia-inherited"
        seen = {}

        def capture(argv, **kwargs):
            name = "paperclip" if Path(argv[0]) == self.node else "hermes"
            seen[name] = kwargs.get("env", os.environ).get("NVIDIA_API_KEY")
            self.assertNotIn(stored, " ".join(argv))
            return Mock(poll=Mock(return_value=None))

        with patch.dict(os.environ, {"NVIDIA_API_KEY": inherited}), \
                patch.object(local_services, "_port_open", return_value=False), \
                patch.object(local_services.subprocess, "Popen", side_effect=capture):
            result = local_services.ensure_local_services(log_dir=self.log_dir, nvidia_api_key=stored)
            self.assertCountEqual(result, ["paperclip", "hermes"])
            self.assertEqual(os.environ["NVIDIA_API_KEY"], inherited)
            self.assertEqual(seen, {"paperclip": None, "hermes": stored})
            self.assertEqual(local_services.ensure_local_services(log_dir=self.log_dir, nvidia_api_key="new-key"), [])
        for path in self.log_dir.iterdir():
            contents = path.read_bytes()
            self.assertNotIn(stored.encode(), contents)
            self.assertNotIn(inherited.encode(), contents)
        with patch.dict(local_services._STARTING, clear=True), \
                patch.object(local_services, "_port_open", return_value=True), \
                patch.object(local_services.subprocess, "Popen") as start:
            for url in ("http://127.0.0.1:8642", "https://gateway.example"):
                self.assertEqual(local_services.ensure_local_services(
                    paperclip_url="", hermes_url=url, log_dir=self.log_dir, nvidia_api_key=stored), [])
            start.assert_not_called()

    def test_waits_for_windows_refusal_instead_of_giving_up_in_400_ms(self):
        def delayed_refusal(address, *, timeout):
            self.assertEqual(address, ("127.0.0.1", 8642))
            if timeout < 1:
                raise TimeoutError
            raise ConnectionRefusedError(errno.ECONNREFUSED, "connection refused")

        with patch.object(local_services.socket, "create_connection", side_effect=delayed_refusal), \
                patch.object(local_services.subprocess, "Popen") as start:
            result = local_services.ensure_local_services(
                paperclip_url="https://paperclip.example.invalid", log_dir=self.log_dir
            )
        self.assertEqual(result, ["hermes"])
        start.assert_called_once()

    def test_does_not_start_if_remote_open_or_local_check_is_blocked(self):
        with patch.object(local_services, "_port_open") as check_port, \
                patch.object(local_services.subprocess, "Popen") as start:
            result = local_services.ensure_local_services(
                "https://paperclip.example.invalid", "https://hermes.example.invalid", log_dir=self.log_dir
            )
            self.assertEqual(result, [])
            check_port.assert_not_called()
            check_port.return_value = True
            self.assertEqual(local_services.ensure_local_services(log_dir=self.log_dir), [])
            for error in (TimeoutError(), PermissionError(errno.EACCES, "socket blocked")):
                check_port.side_effect = error
                self.assertEqual(local_services.ensure_local_services(log_dir=self.log_dir), [])
            start.assert_not_called()
        log = (self.log_dir / "hermes.log").read_text(encoding="utf-8")
        self.assertIn("127.0.0.1:8642 (tiempo de espera agotado)", log)
        self.assertIn(f"127.0.0.1:8642 (PermissionError {errno.EACCES})", log)

    def test_restarts_paperclip_when_the_child_exits_and_port_is_free(self):
        remote_hermes = "https://hermes.example.invalid"
        first = Mock(poll=Mock(return_value=None))
        replacement = Mock(poll=Mock(return_value=None))
        with patch.object(local_services, "_port_open", return_value=False), \
                patch.object(local_services.subprocess, "Popen", side_effect=[first, replacement]) as start:
            self.assertEqual(local_services.ensure_local_services(
                hermes_url=remote_hermes, log_dir=self.log_dir
            ), ["paperclip"])
            first.poll.return_value = 1
            self.assertEqual(local_services.ensure_local_services(
                hermes_url=remote_hermes, log_dir=self.log_dir
            ), ["paperclip"])
            self.assertEqual(start.call_count, 2)

    def test_headless_launcher_uses_only_the_background_services(self):
        data_dir = self.home / "chat data"
        with patch.object(local_services, "ensure_local_services") as start, \
                patch.object(ui, "StoreDB") as open_chat, \
                patch.object(ui, "show_startup_error") as show_error:
            self.assertEqual(ui.main(["--services-only", "--data", str(data_dir)]), 0)
        start.assert_called_once_with(log_dir=data_dir / "services")
        open_chat.assert_not_called()
        show_error.assert_not_called()

    def test_headless_launcher_reads_only_the_selected_nvidia_gateway_key(self):
        data_dir = self.home / "chat data"
        db = StoreDB(data_dir)
        self.addCleanup(db.close)
        db.set_api_key("nvidia", "stored-gateway-key")
        db.set_api_key("openai", "unrelated-key")
        argv = ["--services-only", "--data", str(data_dir)]
        for provider, transport in (("nvidia", "direct"), ("openai", "hermes"), ("nvidia", "hermes")):
            with self.subTest(provider=provider, transport=transport):
                db.set_prefs(default_provider=provider, nvidia_transport=transport)
                with patch.object(local_services, "ensure_local_services") as start, \
                        patch.object(ui, "StoreDB") as desktop, \
                        patch.object(store, "unprotect_text", wraps=store.unprotect_text) as decrypt:
                    self.assertEqual(ui.main(argv), 0)
                    desktop.assert_not_called()
                    if provider == "nvidia" and transport == "hermes":
                        start.assert_called_once_with(log_dir=data_dir / "services", nvidia_api_key="stored-gateway-key")
                        decrypt.assert_called_once()
                    else:
                        start.assert_called_once_with(log_dir=data_dir / "services")
                        decrypt.assert_not_called()

    def test_second_launcher_reuses_child_before_it_binds_the_port(self):
        with patch.object(local_services, "_port_open", return_value=False), \
                patch.object(local_services, "_launch") as start:
            self.assertEqual(local_services.ensure_local_services(hermes_url="", log_dir=self.log_dir), ["paperclip"])
            local_services._STARTING.clear()  # A separate --services-only process has no Popen handle.
            self.assertEqual(local_services.ensure_local_services(hermes_url="", log_dir=self.log_dir), [])
            start.assert_called_once()

    def test_automatic_opencode_turn_uses_local_health_then_requires_the_independent_reviewer(self):
        repo = self.home / "repo"
        _init_git_repo(repo)
        db = StoreDB(self.home / "data")
        self.addCleanup(db.close)
        room = db.register_or_adopt(repo, engine="paperclip", attach_starter_team=False)
        self.stack_patch(patch.dict(os.environ, {"NVIDIA_API_KEY": "fixture"}))
        opencode_settings.configure(room, {
            "enabled": True, "consent": {"approved": True, "data_scope": {"code": True}},
        })
        task = {"issue_id": "pilot", "phase": "execute", "state": "ready", "head_sha": "a" * 40}
        room.d["paperclip"]["active_task"] = task
        self.stack_patch(patch.object(webapp.ChatBackend, "_maybe_autostart_services"))
        backend = webapp.ChatBackend(db)
        pc = Mock(base_url="http://127.0.0.1:3100", api_key="", timeout=3)
        pc.health.return_value = {"ok": True}
        reviewer = Mock(base_url="http://127.0.0.1:8642", api_key="", timeout=3, provider_label="hermes")
        reviewer.verify.side_effect = ConnectionRefusedError("Hermes no disponible.")
        self.stack_patch(patch.object(paperclip_engine, "_paperclip_client", return_value=pc))
        clients = self.stack_patch(patch.object(paperclip_engine, "make_clients", return_value=(pc, reviewer)))
        local_health = self.stack_patch(patch.object(opencode_executor, "health", return_value={"ok": True}))
        self.stack_patch(patch.object(webapp.threading, "Thread", side_effect=lambda target, daemon: Mock(start=target)))

        with patch.object(paperclip_engine, "run_next_turn") as execute:
            backend._drive_paperclip_async(room, mode="step")
            execute.assert_called_once_with(room)
        pc.health.assert_called_once()
        local_health.assert_called_once_with("")
        clients.assert_not_called()
        self.assertEqual(set(backend._service_status[room.id]), {"Paperclip", "OpenCode"})

        task.update(phase="verify", opencode_handoff="accepted-delivery")
        with patch.object(webapp.time, "sleep"), patch.object(paperclip_engine, "reconcile") as reconcile:
            backend._drive_paperclip_async(room, mode="poll")
            reconcile.assert_called_once_with(room)
        reviewer.verify.assert_not_called()
        task.pop("opencode_handoff")
        self.assertFalse(backend._services_ready(room, "verify", mode="step"))
        reviewer.verify.assert_called_once()
        self.assertEqual(set(backend._service_status[room.id]), {"Paperclip", "Hermes"})
        self.assertEqual(backend._live_state(room)["name"], "Hermes")

    def test_inherited_turn_waits_90_seconds_and_resolves_one_incident_after_restart(self):
        repo = self.home / "repo"
        _init_git_repo(repo)
        database = self.home / "data"
        db = StoreDB(database)
        room = db.register_or_adopt(repo, attach_starter_team=False)
        room.set_engine("paperclip")
        room.d["paperclip"]["active_task"] = {
            "issue_id": "issue", "state": "running", "phase": "execute",
            "active_run": {"run_id": "inherited", "state": "running"},
        }
        room.save()
        rid = room.id
        pc = Mock(base_url="http://127.0.0.1:3100", api_key="", timeout=3)
        worker = Mock(base_url="https://openrouter.test", api_key="", timeout=3, provider_label="openrouter")
        worker.verify.return_value = {"ok": True}
        now = [0]
        probes = []

        def health():
            probes.append(now[0])
            if now[0] < 90:
                raise ConnectionRefusedError("Paperclip aún está arrancando.")
            return {"status": "ok"}

        pc.health.side_effect = health
        with patch.object(webapp.ChatBackend, "_maybe_autostart_services"), \
                patch.object(paperclip_engine, "make_clients", return_value=(pc, worker)), \
                patch.object(local_services.time, "monotonic", side_effect=lambda: now[0]):
            backend = webapp.ChatBackend(db)
            for second in range(90):
                now[0] = second
                if second == 10:
                    backend.shutdown()
                    db = StoreDB(database)
                    room = db.rooms[rid]
                    backend = webapp.ChatBackend(db)
                self.assertFalse(backend._services_ready(room, "inherited"))
                self.assertEqual(backend._live_state(room)["phase"], "waiting_service")
            worker.verify.assert_not_called()
            worker.start_run.assert_not_called()
            self.assertLess(len(probes), 15)
            self.assertEqual(len([e for e in room.events() if e.get("service_incident")]), 1)
            now[0] = 125
            with patch.object(webapp.threading, "Thread", side_effect=lambda target, daemon: Mock(start=target)), \
                    patch.object(webapp.time, "sleep"), patch.object(paperclip_engine, "reconcile") as reconcile:
                backend._drive_paperclip_async(room, mode="poll")
                reconcile.assert_called_once_with(room)
            self.assertTrue(backend._services_ready(room, "inherited"))
            events = [e for e in room.events() if e.get("service_incident")]
            self.assertEqual([e["service_incident"]["state"] for e in events], ["available"])
            with patch.object(backend, "_room_runtime_meta", return_value={}), \
                    patch.object(backend, "room_summary", return_value={}):
                delta = backend.serialize_room_delta(room, after_id=events[0]["id"])
            self.assertIn(events[0]["id"], [e["id"] for e in delta["updated_events"]])
            self.assertFalse(room.d["paperclip"]["service_waits"])
            backend.shutdown()

    def test_nvidia_catalogue_without_super_recovers_saved_chat_once(self):
        repo = self.home / "repo"
        _init_git_repo(repo)
        database = self.home / "data"
        db = StoreDB(database)
        try:
            room = db.register_or_adopt(repo, engine="paperclip", attach_starter_team=False)
            mid = room.event("MASTER", "Hola")
            turn = f"chat:{mid}"
            room.d["paperclip"]["service_chat_queue"] = {
                turn: dict(text="Hola", author="MASTER", origin_channel="master",
                           message_id=mid, request_id="saved-chat"),
            }
            room.service_notice(turn, "NVIDIA Nemotron", "failed", "Super no figura en el catálogo.")
        finally:
            db.close()
        db = StoreDB(database)
        self.addCleanup(db.close)
        room = db.rooms[room.id]
        paperclip = Mock(base_url="http://127.0.0.1:3100", api_key="", timeout=3)
        paperclip.health.return_value = {"status": "ok"}
        nvidia = NvidiaNemotronClient("fixture-recovery")
        with patch.object(webapp.ChatBackend, "_maybe_autostart_services"), \
                patch.object(webapp.ChatBackend, "_enqueue_room_job") as enqueue, \
                patch.object(paperclip_engine, "make_clients", return_value=(paperclip, nvidia)), \
                patch.object(nvidia, "models", return_value=[NVIDIA_DEFAULT_MODEL]), \
                patch.object(paperclip_engine, "handle_chat_message") as dispatch:
            backend = webapp.ChatBackend(db)
            enqueue.assert_called_once()
            with patch.object(backend._service_stop, "wait", side_effect=AssertionError("unexpected retry")):
                enqueue.call_args.args[1]()
            self.assertEqual(dispatch.call_count, 1, [e["text"] for e in room.events()])
            self.assertEqual(dispatch.call_args.kwargs["message_id"], mid)
            self.assertEqual(dispatch.call_args.kwargs["request_id"], "saved-chat")
            self.assertFalse(room.d["paperclip"]["service_chat_queue"])
            self.assertFalse(room.d["paperclip"]["service_waits"])
            incidents = [e["service_incident"] for e in room.events() if e.get("service_incident")]
            self.assertEqual([i["state"] for i in incidents], ["available"])

    def test_invalid_key_fails_until_new_credential_is_configured(self):
        from dotchat.hermes import HermesError
        ready = local_services.ServiceReadiness()
        client = Mock(api_key="incorrect", base_url="https://provider.test")
        client.verify.side_effect = HermesError("auth", "Clave rechazada.")
        self.assertEqual(ready.probe("OpenRouter", client, client.verify)[0]["state"], "failed")
        client.api_key = "correct"
        client.verify.side_effect = None
        client.verify.return_value = {"ok": True}
        self.assertEqual(ready.probe("OpenRouter", client, client.verify)[0]["state"], "available")
