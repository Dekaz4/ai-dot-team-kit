import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from dotchat import hermes, paperclip_engine
from dotchat.gitops import git
from dotchat.store import StoreDB
from dotchat.webapp import ChatBackend
from tests.test_paperclip_hermes import MockPaperclipServer, _init_git_repo


class DiscoveryRateLimitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        repo = root / "repo"
        _init_git_repo(repo)
        (repo / "prototype.html").write_text("<html><body>Studio</body></html>", encoding="utf-8")
        git(repo, "add", "prototype.html")
        git(repo, "commit", "-qm", "Existing prototype")
        self.scope = ""
        self.limited = True
        self.posts = []
        test = self

        class Router(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, status, body, headers=()):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                for name, value in headers:
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_GET(self):
                if self.path.endswith("/models"):
                    self.reply(200, {"data": [
                        {"id": "test/free:free", "supported_parameters": ["response_format"]},
                        {"id": "test/other:free", "supported_parameters": ["response_format"]},
                    ]})
                elif self.path.endswith("/key"):
                    self.reply(200, {"data": {"label": "fixture"}})
                else:
                    self.reply(404, {})

            def do_POST(self):
                if not self.path.endswith("/chat/completions"):
                    return self.reply(404, {})
                test.posts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                if test.limited:
                    headers = [("Retry-After", "90")]
                    if test.scope:
                        headers.append(("X-RateLimit-Scope", test.scope))
                    return self.reply(429, {"error": {"code": 429, "message": "Too many requests"}}, headers)
                answer = "Propongo normalizar el nombre antes de componer el saludo."
                self.reply(200, {"choices": [{"message": {"content": json.dumps({"text": answer})},
                                             "finish_reason": "stop"}], "usage": {"total_tokens": 32}})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Router)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        pc = MockPaperclipServer()
        self.addCleanup(pc.close)
        self.home = root / "db"
        self.store = StoreDB(self.home)
        self.addCleanup(lambda: self.store.close())
        self.room = self.store.register_or_adopt(repo, project_name="Free discovery", attach_starter_team=True)
        self.store.set_api_key("paperclip", "", custom_url=pc.url)
        self.store.set_api_key("openrouter", "fixture", custom_url=f"http://127.0.0.1:{server.server_port}")
        self.room.set_engine("paperclip", {"base_url": pc.url})
        self.room.d["paperclip"]["llm_provider"] = "openrouter"
        paperclip_engine.sync_team(self.room)

    def click(self, request_id):
        # Run the real Studio chat worker synchronously. Only queueing, broadcasts
        # and the boot probe are replaced; provider, repository and storage are real fixtures.
        backend = Mock(spec=ChatBackend)
        backend.lock = threading.RLock()
        backend._queued_review_sources = {}
        backend._services_ready.return_value = True
        backend._enqueue_room_job.side_effect = lambda room_id, fn: fn()
        msg_id = self.room.human("Busca mejoras")
        ChatBackend._drive_paperclip_chat_async(
            backend, self.room, text="Busca mejoras", author="MASTER", origin_channel="master",
            message_id=msg_id, request_id=request_id, team_discussion=True, max_hops=0,
            allow_auto_execute=False,
        )

    def assert_one_notice(self, scope):
        events = self.room.events()
        notices = [event for event in events if (event.get("evidence") or {}).get("kind") == "chat_rate_limited"]
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["evidence"]["rate_limit_scope"], scope)
        self.assertIn("429", notices[0]["text"])
        self.assertFalse(notices[0].get("technical"))
        self.assertFalse(any((event.get("evidence") or {}).get("kind") in {"review_failed", "turn_error"}
                             or "El turno de chat falló" in event.get("text", "") for event in events))
        return notices[0]["id"]

    def verify_wait_and_recovery(self, scope):
        self.scope = scope
        now = time.time()
        with patch("time.time", return_value=now), patch.object(hermes, "_OR_RATE_LIMITS", {}):
            self.click("first")
            notice = self.assert_one_notice(scope or "unknown")
            self.assertEqual(len(self.posts), 1)
            self.click("first")
            self.assertEqual(self.assert_one_notice(scope or "unknown"), notice)

        room_id = self.room.id
        second = self.store.create_chat_for_project(self.room.root, title="Otra sala", engine="paperclip")
        second.d["paperclip"]["llm_provider"] = "openrouter"
        second.save()
        self.store.close()
        self.store = StoreDB(self.home)
        with patch.object(hermes, "_OR_RATE_LIMITS", {}):
            with patch("time.time", return_value=now + 5):
                self.room = self.store.rooms[second.id]
                self.click("other-room")
                self.assert_one_notice(scope or "unknown")
                self.assertEqual(self.room.d["paperclip"]["free_chat_notice"]["until"], now + 90)
                self.assertEqual(len(self.posts), 1)
                self.room = self.store.rooms[room_id]
                self.click("fresh-click")
                self.assertEqual(self.assert_one_notice(scope or "unknown"), notice)
                self.assertEqual(len(self.posts), 1)
                rounds = [event for event in self.room.events()
                          if (event.get("evidence") or {}).get("kind") == "review_started"]
                self.assertEqual(len(rounds), 1)
            with patch("time.time", return_value=now + 95):
                self.limited = False
                self.click("first")
                self.assertEqual(len(self.posts), 1, "El mismo request ID ya quedó resuelto antes del reinicio.")
                self.click("after-wait")
                self.assertEqual(len(self.posts), 2)
                self.assertTrue(any("Propongo normalizar" in event.get("text", "") for event in self.room.events()))
                self.assertEqual(self.assert_one_notice(scope or "unknown"), notice)

    def test_account_rate_limit_survives_restart(self):
        self.verify_wait_and_recovery("account")

    def test_unknown_rate_limit_survives_restart(self):
        self.verify_wait_and_recovery("")
