import json
from collections import deque
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from dotchat import hermes, paperclip_engine
from dotchat.gitops import git
from dotchat.store import StoreDB
from dotchat.webapp import ChatBackend
from tests.test_paperclip_hermes import MockPaperclipServer, _init_git_repo


PROPOSAL = {
    "path": "app.py",
    "goal": "Normalizar el nombre sin modificar el prefijo del saludo.",
    "criteria": ["greet(' Ana ') devuelve 'hola Ana'.", "greet('Ana') conserva 'hola Ana'."],
}
ACCOUNT_LIMIT = (429, {"Retry-After": "90", "X-RateLimit-Scope": "account"},
                 {"error": {"message": "Account rate limit"}})


def completion(text, stance, *, finish="stop"):
    content = json.dumps({"text": text, "stance": stance, "proposal": PROPOSAL})
    return 200, {}, {"choices": [{"message": {"content": content}, "finish_reason": finish}],
                     "usage": {"total_tokens": 40}}


class StudioReviewResumeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.repo, self.home = root / "repo", root / "state"
        _init_git_repo(self.repo)
        (self.repo / "prototype.html").write_text("<html><body>Studio</body></html>", encoding="utf-8")
        git(self.repo, "add", "prototype.html")
        git(self.repo, "commit", "-qm", "Fixture with an existing prototype")
        self.sha = git(self.repo, "rev-parse", "HEAD")
        self.paperclip = MockPaperclipServer()
        self.addCleanup(self.paperclip.close)
        self.responses = deque()
        self.posts = []
        test = self

        class Router(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, status, headers, body):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_GET(self):
                if self.path.endswith("/models"):
                    return self.reply(200, {}, {"data": [
                        {"id": "test/model-1:free", "supported_parameters": ["response_format"]},
                        {"id": "test/model-2:free", "supported_parameters": ["response_format"]},
                    ]})
                if self.path.endswith("/key"):
                    return self.reply(200, {}, {"data": {"label": "studio-test"}})
                self.reply(404, {}, {})

            def do_POST(self):
                if not self.path.endswith("/chat/completions"):
                    return self.reply(404, {}, {})
                test.posts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                if not test.responses:
                    return self.reply(503, {}, {"error": {"message": "Unexpected inference in the test"}})
                self.reply(*test.responses.popleft())

        server = ThreadingHTTPServer(("127.0.0.1", 0), Router)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.store = StoreDB(self.home)
        self.addCleanup(lambda: self.store.close())
        self.room = self.store.register_or_adopt(self.repo, project_name="Studio", attach_starter_team=True)
        # Match the user's room: Valeria opens the project review and Brais verifies her proposal.
        frontend = next(mid for mid in self.room.d["members"] if self.store.members[mid]["profile"] == "frontend")
        self.store.update_member(frontend, name="Valeria")
        self.store.set_api_key("paperclip", "", custom_url=self.paperclip.url)
        self.store.set_api_key("openrouter", "fixture", custom_url=f"http://127.0.0.1:{server.server_port}")
        self.room.set_engine("paperclip", {"base_url": self.paperclip.url})
        self.room.d["paperclip"]["llm_provider"] = "openrouter"
        paperclip_engine.sync_team(self.room)
        self.local_heads = git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.clock = stack.enter_context(patch("time.time", return_value=time.time()))
        stack.enter_context(patch.object(hermes, "_OR_RATE_LIMITS", {}))
        stack.enter_context(patch.object(ChatBackend, "_maybe_autostart_services", return_value=None))
        stack.enter_context(patch.object(ChatBackend, "_services_ready", return_value=True))
        # Preserve ordered Studio jobs, including queued jobs competing for the same checkpoint.
        self.jobs = deque()
        stack.enter_context(patch.object(ChatBackend, "_enqueue_room_job",
                                        lambda backend, room_id, fn: self.jobs.append(fn)))
        self.backend = ChatBackend(self.store)

    def submit(self, text, key):
        message = self.room.human(text)
        self.backend._drive_paperclip_chat_async(
            self.room, text=text, author="MASTER", origin_channel="master", message_id=message,
            request_id=key, team_discussion=text == "Busca mejoras", try_orchestrate=text == "Sigue",
            allow_auto_execute=False if text == "Busca mejoras" else None,
        )
        return message

    def drain(self):
        while self.jobs:
            self.jobs.popleft()()

    def events(self, kind):
        return [event for event in self.room.events() if (event.get("evidence") or {}).get("kind") == kind]

    def pause_reviewer(self):
        self.responses.extend([
            completion("@Brais, en app.py greet conserva los espacios. Propongo aplicar strip al nombre.", "propose"),
            ACCOUNT_LIMIT,
        ])
        message_id = self.submit("Busca mejoras", "discovery")
        self.drain()
        self.assertEqual(len(self.posts), 2)
        review = self.room.d["paperclip"]["pending_review"]
        self.assertEqual((review["message_id"], review["revision"], review["state"]),
                         (message_id, self.sha, "rate_limited"))
        self.assertEqual(len(self.events("chat_reply")), 1)
        self.assertEqual(len(self.events("chat_rate_limited")), 1)
        return review["review_id"]

    def reopen(self):
        room_id = self.room.id
        self.store.close()
        hermes._OR_RATE_LIMITS.clear()
        self.store = StoreDB(self.home)
        self.room = self.store.rooms[room_id]
        self.backend = ChatBackend(self.store)

    def assert_no_implementation(self):
        self.assertFalse(self.room.d["paperclip"].get("active_task"))
        self.assertFalse(self.paperclip.issues)
        self.assertFalse(self.paperclip.runs)
        self.assertFalse(self.room.d.get("github_deliveries"))

    def test_first_agent_rate_limited_then_compact_proposal_reaches_brais(self):
        self.responses.append(ACCOUNT_LIMIT)
        first_message = self.submit("Busca mejoras", "first-discovery")
        self.drain()
        self.assertEqual(len(self.posts), 1)
        self.assertFalse(self.events("chat_reply"))
        review = self.room.d["paperclip"]["pending_review"]
        self.assertEqual((review["message_id"], review["revision"], review["state"]),
                         (first_message, self.sha, "rate_limited"))
        review_id = review["review_id"]
        self.reopen()
        self.submit("Sigue", "manual-one")
        self.submit("Sigue", "manual-two")
        self.drain()
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(len(self.events("chat_rate_limited")), 1)
        self.clock.return_value = review["retry_after_until"] + 1
        self.responses.extend([
            completion("SALIDA PARCIAL DESCARTABLE", "propose", finish="length"),
            completion("@Brais, en app.py greet añade espacios innecesarios al saludo; usa strip.", "propose"),
            completion("De acuerdo. Compruebo app.py con greet(' Ana ') y greet('Ana').", "agree"),
        ])
        self.backend._check_pending_review(self.room)
        self.drain()
        self.assertEqual(len(self.posts), 4, "429, diagnóstico truncado, compacto de Valeria y revisión de Brais.")
        replies = self.events("chat_reply")
        self.assertEqual([r["author"] for r in replies], ["Valeria", "Brais"])
        self.assertFalse(any("SALIDA PARCIAL DESCARTABLE" in e.get("text", "") for e in self.room.events()))
        pc = self.room.d["paperclip"]
        self.assertEqual((pc["pending_review"]["review_id"], pc["pending_review"]["state"]), (review_id, "completed"))
        self.assertEqual((pc["last_proposal"]["path"], pc["last_proposal"]["revision"]), ("app.py", self.sha))
        self.assertTrue(pc["last_proposal"]["criteria"])
        self.assertEqual(git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads"), self.local_heads)
        self.assert_no_implementation()

    def test_double_continue_and_scheduler_resume_only_brais_on_the_reviewed_sha(self):
        original_review = self.pause_reviewer()
        first_reply = self.events("chat_reply")[0]["id"]
        self.reopen()
        self.submit("Sigue", "continue-once")
        self.submit("Sigue", "continue-twice")
        self.drain()
        self.assertEqual(len(self.posts), 2)
        self.assertEqual(len(self.events("review_started")), 1)
        self.assertEqual(len(self.events("chat_rate_limited")), 1)
        self.assert_no_implementation()
        pending = self.room.d["paperclip"]["pending_review"]
        self.assertEqual(pending["review_id"], original_review)
        self.clock.return_value = pending["retry_after_until"] + 1
        self.responses.extend([
            completion("SALIDA PARCIAL DESCARTABLE", "agree", finish="length"),
            completion("De acuerdo. Verifico app.py con greet(' Ana ') y greet('Ana').", "agree"),
        ])
        self.backend._check_pending_review(self.room)
        self.submit("Sigue", "continue-at-expiry")
        self.drain()
        self.assertEqual(len(self.posts), 4, "Sólo Brais y su reintento compacto necesitan inferencia.")
        replies = self.events("chat_reply")
        self.assertEqual([r["id"] for r in replies[:-1]], [first_reply])
        self.assertEqual(replies[-1]["author"], "Brais")
        self.assertFalse(any("SALIDA PARCIAL DESCARTABLE" in e.get("text", "") for e in self.room.events()))
        pc = self.room.d["paperclip"]
        self.assertEqual(pc["pending_review"]["state"], "completed")
        self.assertEqual(pc["pending_review"]["review_id"], original_review)
        self.assertEqual((pc["last_proposal"]["path"], pc["last_proposal"]["revision"]), ("app.py", self.sha))
        self.assertTrue(pc["last_proposal"]["criteria"])
        self.assertEqual(git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads"), self.local_heads)
        self.assertFalse(git(self.repo, "status", "--porcelain"))
        self.assert_no_implementation()

    def test_two_continues_queued_before_review_starts_do_not_launch_implementation(self):
        self.responses.extend([
            completion("@Brais, en app.py greet conserva los espacios. Propongo aplicar strip al nombre.", "propose"),
            completion("De acuerdo. Verifico app.py con greet(' Ana ') y greet('Ana').", "agree"),
        ])
        original_message = self.submit("Busca mejoras", "queued-discovery")
        self.submit("Sigue", "queued-continue-one")
        self.submit("Sigue", "queued-continue-two")
        self.assertFalse(self.posts)

        self.drain()

        review = self.room.d["paperclip"]["pending_review"]
        self.assertEqual((review["message_id"], review["state"]), (original_message, "completed"))
        self.assertEqual(len(self.events("review_started")), 1)
        self.assertEqual(len(self.posts), 2)
        self.assert_no_implementation()

    def test_external_revision_change_requires_new_review_before_inference(self):
        original_review = self.pause_reviewer()
        self.reopen()
        git(self.repo, "commit", "--allow-empty", "-qm", "External change before the retry")
        self.clock.return_value = self.room.d["paperclip"]["pending_review"]["retry_after_until"] + 1
        self.backend._check_pending_review(self.room)
        self.drain()
        pending = self.room.d["paperclip"]["pending_review"]
        self.assertEqual((pending["review_id"], pending["revision"], pending["state"]),
                         (original_review, self.sha, "stale"))
        self.assertEqual(len(self.posts), 2)
        self.assertFalse(self.room.d["paperclip"].get("last_proposal"))
        self.assert_no_implementation()
