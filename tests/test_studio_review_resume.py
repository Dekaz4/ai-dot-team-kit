import json
from collections import deque
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from dotchat import hermes, nvidia, paperclip_engine, webapp
from dotchat.gitops import git
from dotchat.store import StoreDB
from dotchat.webapp import ChatBackend
from tests.test_paperclip_hermes import MockPaperclipServer, _init_git_repo
from tests.test_nvidia_transport import NvidiaResponse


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

    def test_owner_delegates_after_closed_release_and_followups_stay_on_one_job(self):
        self.store.set_prefs(auto_work=True, delegated=True)
        pc = self.room.d["paperclip"]
        pc["auto_chain"] = {"paused": True, "active": False, "release_stage": "done", "finishing": False}
        self.room.save()
        self.responses.extend([
            completion("@Brais, en app.py greet conserva los espacios. Propongo aplicar strip al nombre.", "propose"),
            completion("De acuerdo. Verifico app.py con greet(' Ana ') y greet('Ana').", "agree"),
        ])
        server = ThreadingHTTPServer(("127.0.0.1", 0), webapp.make_handler(self.backend, None))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def send(key, text):
            request = Request(f"http://127.0.0.1:{server.server_port}/api/send",
                              data=json.dumps(dict(room_id=self.room.id, text=text, request_id=key)).encode(),
                              headers={"Content-Type": "application/json", "X-DotChat-Token": self.backend.token})
            with urlopen(request, timeout=30) as reply:
                return json.load(reply)

        send("start", "Seguid mejorando esto")
        send("start", "Seguid mejorando esto")
        send("status", "?")
        send("choose", "Que decida el equipo")
        self.assertEqual(len(self.events("task_status")), 1)
        self.assertEqual(len(self.jobs), 1)
        self.assertFalse(self.posts)
        self.drain()
        self.assertEqual(len(self.events("review_started")), 1, str(self.room.events()[-2:]))
        self.assertEqual(len(self.posts), 2)
        self.assertEqual(len(set(e["author"] for e in self.events("chat_reply"))), 2)
        self.assertEqual(len(self.events("auto_launch")), 1, str(self.room.events()[-2:]))
        task = pc["active_task"]
        self.assertEqual(task["base_sha"], self.sha)
        self.assertEqual(task["path"], "app.py")
        self.assertNotEqual(task["implementer"]["name"], task["reviewer"]["name"])
        send("follow", "Pues que lo haga")
        self.drain()
        self.assertEqual(pc["active_task"]["issue_id"], task["issue_id"])
        self.assertEqual(len(self.posts), 2)
        self.assertFalse(self.events("master_answer"))
        self.assertEqual(len(self.events("task_status")), 2)
        self.assertEqual(self.events("task_status")[-1]["evidence"]["issue_id"], task["issue_id"])

    def test_team_choice_is_read_only_without_delegation_and_cannot_override_manual_pause(self):
        from dotchat import master_orchestrator
        self.store.set_prefs(auto_work=False, delegated=False)
        for text in ("Que decida el equipo", "Pues que lo haga", "@equipo, seguid mejorando esto"):
            self.assertTrue(master_orchestrator.team_order(text))
        for text in ("No sigáis mejorando esto", "¿Que decida el equipo?", "Que decida el equipo sin tocar nada"):
            self.assertFalse(master_orchestrator.team_order(text))
        self.responses.extend([
            completion("@Brais, en app.py propongo recortar espacios al nombre.", "propose"),
            completion("De acuerdo con el cambio de app.py.", "agree"),
        ])

        def send(text):
            self.backend._drive_paperclip_chat_async(
                self.room, text=text, author="MASTER", origin_channel="master",
                message_id=self.room.human(text), request_id=text, try_orchestrate=True)
            self.drain()

        send("Que decida el equipo")
        self.assertEqual(len(self.posts), 2)
        self.assertFalse(self.room.d["paperclip"].get("active_task"))
        self.room.d["blocked"] = True
        self.store.set_prefs(auto_work=True, delegated=True)
        send("Seguid mejorando esto")
        send("Pues que lo haga")
        self.assertEqual(len(self.posts), 2)
        self.assertTrue(self.room.d["blocked"])
        self.assertFalse(self.room.d["paperclip"].get("active_task"))
        self.assertFalse(self.events("master_answer"))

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

    def fake_nvidia_requests(self):
        self.enterContext(patch.dict(os.environ, {"NVIDIA_API_KEY": "test-key-not-a-credential"}))
        self.room.d["paperclip"]["llm_provider"] = "nvidia"
        self.room.save()
        self.enterContext(patch.object(nvidia, "_CATALOGS", {}))
        self.enterContext(patch.object(nvidia, "_REJECTED_MODELS", {}))
        nvidia_requests = []

        def fake_nvidia(request, *, timeout):
            if request.full_url.endswith("/models"):
                return NvidiaResponse({"data": [{"id": nvidia.NVIDIA_DEFAULT_MODEL}]})
            self.assertTrue(request.full_url.endswith("/chat/completions"))
            nvidia_requests.append(json.loads(request.data))
            return NvidiaResponse(self.responses.popleft()[2])

        self.enterContext(patch.object(nvidia, "_opener")).return_value.open.side_effect = fake_nvidia
        return nvidia_requests

    def test_improve_everything_retries_each_speaker_once_at_the_same_revision(self):
        self.store.set_prefs(auto_work=False, delegated=False)
        requests = self.fake_nvidia_requests()
        self.responses.extend([
            completion("TRUNCADO DE APERTURA", "propose", finish="length"),
            completion("@Brais, en app.py usa strip en el nombre.", "propose"),
            completion("TRUNCADO DEL REVISOR", "agree", finish="length"),
            completion("De acuerdo. Compruebo app.py con Ana y con espacios.", "agree"),
        ])
        text = "mejoralo todo"
        self.backend._drive_paperclip_chat_async(
            self.room, text=text, author="MASTER", origin_channel="master",
            message_id=self.room.human(text), request_id="improve", try_orchestrate=True)
        self.drain()
        self.assertEqual(len(requests), 4, str(self.room.events()[-1]))
        for normal, compact in ((requests[0], requests[1]), (requests[2], requests[3])):
            self.assertIn(normal["max_tokens"], (1600, 2400))
            self.assertEqual(compact["max_tokens"], 4096)
            self.assertEqual(compact["model"], normal["model"])
            self.assertLess(len(str(compact["messages"])), len(str(normal["messages"])))
        self.assertEqual(json.loads(requests[3]["messages"][1]["content"])["revision"], self.sha)
        self.assertEqual([e["author"] for e in self.events("chat_reply")], ["Valeria", "Brais"])
        self.assertEqual(len(self.events("compact_chat_retry")), 2)
        self.assertNotIn("TRUNCADO", str(self.room.events()))
        self.assertEqual(self.room.d["paperclip"]["pending_review"]["state"], "completed")
        self.assert_no_implementation()

    def legacy_length(self):
        owner = self.room.human("mejoralo todo")
        self.room.event("MASTER IA", "Revisión.", reply=owner,
                        evidence={"kind": "review_started", "revision": self.sha})
        proposal = self.room.event("Valeria", "Mejoraría app.py.", reply=owner,
                                   evidence={"kind": "chat_reply", "run_id": "first"})
        self.room.event("MASTER IA", "Relevo.", reply=proposal, evidence={"kind": "team_handoff"})
        self.room.event("MASTER IA", "Brais agotó el límite.", reply=proposal,
                        evidence={"kind": "incomplete_chat_reply", "finish_reason": "length",
                                  "revision": self.sha, "agent": "Brais", "compact_retry": False,
                                  "max_tokens": 700, "run_id": "old-cut"})
        return owner

    def test_legacy_length_can_be_rechecked_by_owner_and_repeated_length_is_terminal(self):
        self.store.set_prefs(auto_work=False, delegated=False)
        requests = self.fake_nvidia_requests()
        owner = self.legacy_length()
        self.responses.extend([
            completion("@Brais, en app.py valida el nombre con strip.", "propose"),
            completion("TRUNCADO 1", "agree", finish="length"),
            completion("TRUNCADO 2", "agree", finish="length"),
        ])
        self.submit("Sigue", "recover")
        self.drain()
        review = self.room.d["paperclip"]["pending_review"]
        self.assertEqual((review["message_id"], review["revision"], review["state"]),
                         (owner, self.sha, "incomplete"))
        self.assertEqual(len(requests), 3)
        self.assertEqual(self.events("incomplete_chat_reply")[-1]["evidence"]["max_tokens"], 4096)
        self.assertNotIn("TRUNCADO", str(self.room.events()))
        self.submit("Sigue", "again")
        self.drain()
        self.assertTrue(self.events("task_status"))
        self.assertEqual(len(requests), 3)
        self.assert_no_implementation()

    def test_legacy_length_does_not_transfer_an_old_request_to_a_new_revision(self):
        self.legacy_length()
        git(self.repo, "commit", "--allow-empty", "-qm", "Different revision")
        self.submit("Sigue", "stale")
        self.drain()
        self.assertTrue(self.events("review_stale"))
        self.assertFalse(self.posts)
        self.assert_no_implementation()

    def test_consults_cannot_resume_paused_work_or_reset_its_counters(self):
        from urllib.error import HTTPError
        server = ThreadingHTTPServer(("127.0.0.1", 0), webapp.make_handler(self.backend, None))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def consult(mode):
            request = Request(f"http://127.0.0.1:{server.server_port}/api/consult",
                              data=json.dumps(dict(room_id=self.room.id, mode=mode)).encode(),
                              headers={"Content-Type": "application/json", "X-DotChat-Token": self.backend.token})
            with urlopen(request, timeout=30) as reply:
                return json.load(reply)

        self.store.set_prefs(auto_work=True, delegated=True)
        pc = self.room.d["paperclip"]
        original = dict(completed=4, consecutive_inconclusive=1, active=False, paused=True)
        pc["auto_chain"] = dict(original)
        self.room.d["blocked"] = True
        for mode in ("team", "inspect", "search"):
            with self.assertRaises(HTTPError) as err:
                consult(mode)
            self.assertEqual(err.exception.code, 400)
            err.exception.close()
            self.assertTrue(self.room.d["blocked"])
            self.assertEqual(pc["auto_chain"], original)
        self.room.d["blocked"] = False
        pc["chat_run"] = dict(state="pending_recovery", run_id="work-in-progress")
        with self.assertRaises(HTTPError) as err:
            consult("search")
        self.assertEqual(err.exception.code, 400)
        err.exception.close()
        self.assertEqual(pc["auto_chain"], original)
        self.assertFalse(self.jobs)
        pc["chat_run"] = None
        for mode in ("inspect", "team"):
            consult(mode)
            self.assertEqual(pc["auto_chain"], original)
        self.assertFalse(self.posts)

    def test_chat_commit_request_recovers_reviewer_then_delivers_one_scoped_commit(self):
        project = "https://github.com/Dekaz4/ai-dot-team-kit"
        git(self.repo, "remote", "add", "origin", project + ".git")
        self.store.set_prefs(auto_work=True, delegated=True)
        nvidia_requests = self.fake_nvidia_requests()
        server = ThreadingHTTPServer(("127.0.0.1", 0), webapp.make_handler(self.backend, None))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def post(endpoint, **body):
            request = Request(f"http://127.0.0.1:{server.server_port}/api/" + endpoint,
                              data=json.dumps(dict(room_id=self.room.id, **body)).encode(),
                              headers={"Content-Type": "application/json", "X-DotChat-Token": self.backend.token})
            with urlopen(request, timeout=30) as reply:
                return json.load(reply)

        text = f"@equipo haced una aportacion a este proyecto {project} y haced un commit"
        post("paperclip/opencode", action="save", enabled=True,
             consent={"approved": True, "data_scope": {"code": True, "messages": False, "memory": False}})
        self.responses.extend([
            completion("@Brais, en app.py greet conserva los espacios. Propongo aplicar strip al nombre.", "propose"),
            completion("SALIDA PARCIAL DESCARTABLE", "agree", finish="length"),
            completion("De acuerdo. Verifico app.py con greet(' Ana ') y greet('Ana').", "agree"),
        ])
        post("send", text=text, request_id="team-contribution")
        self.drain()
        post("send", text=text, request_id="team-contribution")
        self.drain()
        pc = self.room.d["paperclip"]
        self.assertEqual(len(nvidia_requests), 3)
        self.assertFalse(self.posts)
        retry, = self.events("compact_chat_retry")
        self.assertEqual((retry["evidence"]["agent"], retry["evidence"]["file"], retry["evidence"]["revision"]),
                         ("Brais", "app.py", self.sha))
        self.assertFalse(any("SALIDA PARCIAL DESCARTABLE" in e["text"] for e in self.room.events()))
        task = pc["active_task"]
        self.assertTrue(task, "An agreed commit request should become a Paperclip implementation task.")
        self.assertEqual((task["base_sha"], task["allowed_paths"]), (self.sha, ["app.py"]))
        self.assertEqual(len(self.paperclip.issues), 1)

        def implementation(**job):
            self.assertEqual(list(job["files"]), ["app.py"])
            content = job["files"]["app.py"].replace(" + name", " + name.strip()")
            changes = [{"path": "app.py", "content": content}]
            return {"text": json.dumps({"base_sha": self.sha, "changes": changes}),
                    "model": job["model"], "finish_reason": "stop", "usage": {}}

        finished = threading.Event()
        run_turn = paperclip_engine.run_next_turn
        result = {}

        def finish_after_implementation(*args, **kwargs):
            try:
                result.update(run_turn(*args, **kwargs))
            finally:
                self.backend.running = False
                finished.set()

        with patch("dotchat.opencode_executor.run_execute", side_effect=implementation) as executor, \
                patch.object(paperclip_engine, "run_next_turn", side_effect=finish_after_implementation):
            scheduler = threading.Thread(target=self.backend.loop, daemon=True)
            scheduler.start()
            try:
                self.assertTrue(finished.wait(30), "The background scheduler did not finish implementation.")
            finally:
                self.backend.running = False
                scheduler.join(10)
        self.assertTrue(result.get("accepted"), result)
        executor.assert_called_once()
        self.assertEqual(len(task["deliveries"]), 1)
        self.assertEqual(git(self.repo, "rev-list", "--count", self.sha + ".." + task["branch_ref"]), "1")
        self.assertEqual(git(self.repo, "diff", "--name-only", self.sha, task["branch_ref"]), "app.py")
        self.assertEqual(git(self.repo, "rev-parse", "main"), self.sha)
        self.assertEqual(task["phase"], "verify")
        self.assertNotEqual(task["implementer"]["agent_id"], task["reviewer"]["agent_id"])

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
