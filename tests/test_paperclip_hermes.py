"""End-to-end acceptance tests for Paperclip + Hermes integration (Fases 0-5 & 7 acceptance criteria)."""
from http import HTTPStatus
from http.client import IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from dotchat import automation, backup, dot_link, hermes, paperclip, paperclip_engine, preview, providers, runtime, webapp
from dotchat.gitops import git
from dotchat.nvidia import NvidiaNemotronClient
from dotchat.router import NVIDIA_DEFAULT_MODEL, NVIDIA_SUPER_MODEL
from dotchat.store import StoreDB
from dotkit import cli as dotkit_cli
from dotkit import validators


def _init_git_repo(repo: Path):
    repo.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    def run_git(*args):
        p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True, creationflags=flags)
        return p.stdout.strip()
    run_git("init", "-b", "main")
    run_git("config", "core.autocrlf", "false")
    run_git("config", "user.name", "Test Operator")
    run_git("config", "user.email", "operator@example.local")
    (repo / "app.py").write_text("def greet(name):\n    return 'hola ' + name\n", encoding="utf-8")
    (repo / "other.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "test_app.py").write_text(
        "import unittest\nfrom app import greet\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_greet(self):\n"
        "        self.assertTrue(greet('Dekaz').startswith('hola'))\n",
        encoding="utf-8",
    )
    run_git("add", ".")
    run_git("commit", "-m", "initial commit")
    return run_git("rev-parse", "HEAD")


class CandidateTestFeedbackTests(unittest.TestCase):
    def test_summary_retains_the_failing_case_and_protects_test_values(self):
        output = "FAIL: test_display (tests.test_user.Name)\nAssertionError: 'private value' != 'private value!'"
        failure = hermes.CandidateTestFailure("unit", {"stdout": output}, "app.py")
        self.assertEqual(failure.test_name, "test_display")
        self.assertIn("índice 13", failure.detail)
        self.assertNotIn("private", str(failure))
        numeric = hermes.CandidateTestFailure("unit", {"stdout": "AssertionError: 2 != 1"}, "app.py")
        self.assertIn("2 != 1", numeric.detail)


class MockHermesServer:
    """Real local HTTP server implementing Hermes Gateway endpoints (/health, /v1/capabilities, /v1/models, /v1/runs)."""

    def __init__(self, api_key="hermes-secret-test"):
        self.api_key = api_key
        self.runs = {}
        self.next_response = None
        self.drop_after_store = False
        self.seen_session_keys = []
        self.cancelled = []
        self.run_calls = 0
        self.stream_chunks: list[str] | None = None
        self.stream_calls = []

        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _send(self, code, data):
                raw = json.dumps(data).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _auth(self):
                if parent.api_key and self.headers.get("Authorization") != f"Bearer {parent.api_key}":
                    self._send(401, {"error": "unauthorized"})
                    return False
                return True

            def do_GET(self):
                if not self._auth():
                    return
                if self.path == "/health":
                    return self._send(200, {"status": "ok", "service": "hermes-gateway"})
                if self.path == "/v1/capabilities":
                    return self._send(200, {"tools": ["read_only", "propose_patch"], "session_key_strategy": "run"})
                if self.path == "/v1/models":
                    return self._send(200, {"data": [{"id": "gpt-6-luna"}, {"id": "gpt-6.2-sol"}, {"id": "gpt-6.2-astra"}, {"id": "gpt-5-mini"}]})
                if self.path.startswith("/v1/runs/"):
                    rid = self.path.split("/v1/runs/", 1)[1]
                    if rid not in parent.runs:
                        return self._send(404, {"error": "not found"})
                    return self._send(200, parent.runs[rid])
                self._send(404, {"error": "not found"})

            def do_POST(self):
                if not self._auth():
                    return
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                if self.path == "/v1/chat/completions" and parent.stream_chunks is not None:
                    parent.stream_calls.append(body)
                    if not body.get("stream"):
                        return self._send(200, {"choices": [{"message": {"content": "".join(parent.stream_chunks)}}]})
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for delta in parent.stream_chunks:
                        pkt = {"choices": [{"delta": {"content": delta}}]}
                        self.wfile.write(("data: " + json.dumps(pkt) + "\n\n").encode("utf-8"))
                        self.wfile.flush()
                        time.sleep(0.14)
                    self.wfile.write(b'data: {"choices":[{"finish_reason":"stop"}],"usage":{"total_tokens":20}}\n\ndata: [DONE]\n\n')
                    return
                if self.path == "/v1/runs":
                    parent.run_calls += 1
                    skey = self.headers.get("X-Hermes-Session-Key", "")
                    parent.seen_session_keys.append(skey)
                    rid = body["run_id"]
                    if callable(parent.next_response):
                        result = parent.next_response(body)
                    elif isinstance(parent.next_response, dict):
                        result = dict(parent.next_response)
                    else:
                        result = {"state": "completed", "finish_reason": "stop", "text": "{}", "usage": {"total_tokens": 20}}
                    result.setdefault("run_id", rid)
                    result.setdefault("model", body.get("model", "gpt-6.2-sol"))
                    parent.runs[rid] = result
                    if parent.drop_after_store:
                        parent.drop_after_store = False
                        # Simulate abrupt TCP drop right after Hermes accepted & completed the run!
                        self.connection.close()
                        return
                    return self._send(200, result)
                if self.path.startswith("/v1/runs/") and self.path.endswith("/cancel"):
                    rid = self.path.split("/v1/runs/", 1)[1].rsplit("/cancel", 1)[0]
                    parent.cancelled.append(rid)
                    if rid in parent.runs:
                        parent.runs[rid]["state"] = "cancelled"
                    return self._send(200, {"run_id": rid, "state": "cancelled"})
                self._send(404, {"error": "not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class MockPaperclipServer:
    """Real local HTTP server implementing Paperclip REST API."""

    def __init__(self, require_onboarding_approval=False):
        self.require_onboarding_approval = require_onboarding_approval
        self.projects = {}
        self.agents = {}
        self.approvals = {}
        self.issues = {}
        self.issues_by_key = {}
        self.comments = []
        self.runs = {}
        self.cancelled_runs = []
        self.pairing_tests = []
        self._issue_seq = 0

        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def _send(self, code, data):
                raw = json.dumps(data).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                if parsed.path in ("/api/health", "/health"):
                    return self._send(200, {"status": "ok", "service": "paperclip"})
                if parsed.path.startswith("/api/projects/") and parsed.path.endswith("/issues"):
                    pid = parsed.path.split("/api/projects/", 1)[1].rsplit("/issues", 1)[0]
                    key = qs.get("idempotency_key", [None])[0]
                    items = [i for i in parent.issues.values() if i["project_id"] == pid]
                    if key:
                        items = [i for i in items if i.get("idempotency_key") == key]
                    return self._send(200, {"issues": items})
                if parsed.path.startswith("/api/issues/"):
                    iid = parsed.path.split("/api/issues/", 1)[1].split("/", 1)[0]
                    if iid not in parent.issues:
                        return self._send(404, {"error": "not found"})
                    return self._send(200, parent.issues[iid])
                if parsed.path.startswith("/api/runs/"):
                    rid = parsed.path.split("/api/runs/", 1)[1].split("/", 1)[0]
                    if rid not in parent.runs:
                        return self._send(404, {"error": "not found"})
                    return self._send(200, parent.runs[rid])
                self._send(404, {"error": "not found"})

            def do_PATCH(self):
                parsed = urlparse(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                if parsed.path.startswith("/api/issues/"):
                    iid = parsed.path.split("/api/issues/", 1)[1]
                    if iid not in parent.issues:
                        return self._send(404, {"error": "not found"})
                    parent.issues[iid].update(body)
                    return self._send(200, parent.issues[iid])
                self._send(404, {"error": "not found"})

            def do_POST(self):
                parsed = urlparse(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                if "/projects" in parsed.path and parsed.path.startswith("/api/companies/"):
                    key = body["repo_root"]
                    if key not in parent.projects:
                        parent.projects[key] = {"id": f"proj-{len(parent.projects) + 1}", **body}
                    return self._send(200, parent.projects[key])
                if parsed.path.endswith("/agents/sync"):
                    pid = body["profile_id"]
                    aid = f"agent-{pid}"
                    parent.agents[aid] = body
                    if parent.require_onboarding_approval and aid not in parent.approvals:
                        ap_id = f"appr-{pid}"
                        return self._send(200, {"agent_id": aid, "status": "pending_approval", "approval_required": True, "approval_id": ap_id})
                    return self._send(200, {"agent_id": aid, "status": "active", "approval_required": False})
                if "/approvals/" in parsed.path and parsed.path.endswith("/approve"):
                    ap_id = parsed.path.split("/approvals/", 1)[1].rsplit("/approve", 1)[0]
                    parent.approvals[ap_id] = True
                    return self._send(200, {"ok": True, "approval_id": ap_id})
                if parsed.path.startswith("/api/projects/") and parsed.path.endswith("/issues"):
                    pid = parsed.path.split("/api/projects/", 1)[1].rsplit("/issues", 1)[0]
                    ikey = body["idempotency_key"]
                    if ikey in parent.issues_by_key:
                        return self._send(200, parent.issues_by_key[ikey])
                    parent._issue_seq += 1
                    iid = f"ISS-{parent._issue_seq}"
                    issue = {"id": iid, "project_id": pid, "state": "open", "phase": "execute", "head_sha": body["base_sha"], **body}
                    parent.issues[iid] = issue
                    parent.issues_by_key[ikey] = issue
                    return self._send(200, issue)
                if parsed.path.startswith("/api/issues/") and parsed.path.endswith("/claim"):
                    return self._send(200, {"ok": True, **body})
                if parsed.path.startswith("/api/issues/") and parsed.path.endswith("/comments"):
                    parent.comments.append(body)
                    return self._send(200, {"ok": True, "id": f"cmt-{len(parent.comments)}"})
                if parsed.path.startswith("/api/issues/") and parsed.path.endswith("/runs"):
                    rid = body["run_id"]
                    parent.runs[rid] = {"run_id": rid, "state": "running", **body}
                    return self._send(200, parent.runs[rid])
                if parsed.path.startswith("/api/runs/") and parsed.path.endswith("/cancel"):
                    rid = parsed.path.split("/api/runs/", 1)[1].rsplit("/cancel", 1)[0]
                    parent.cancelled_runs.append(rid)
                    if rid in parent.runs:
                        parent.runs[rid]["state"] = "cancelled"
                    return self._send(200, {"run_id": rid, "state": "cancelled"})
                if parsed.path == "/api/pairing/test":
                    parent.pairing_tests.append(body)
                    return self._send(200, {"ok": True, "echo": body})
                self._send(404, {"error": "not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class PaperclipHermesAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / "repo"
        self.home = self.base / "home"
        self.base_sha = _init_git_repo(self.repo)
        self.hermes_srv = MockHermesServer()
        self.pc_srv = MockPaperclipServer()
        self.db = StoreDB(self.home)
        self.room = self.db.register_or_adopt(self.repo, project_name="demo-proj", attach_starter_team=True)
        self.db.set_api_key("paperclip", "", custom_url=self.pc_srv.url)
        self.db.set_api_key("hermes", self.hermes_srv.api_key, custom_url=self.hermes_srv.url)

    def tearDown(self):
        try:
            self.db.close()
        except Exception:
            pass
        self.hermes_srv.close()
        self.pc_srv.close()
        self.tmp.cleanup()

    def _enable_paperclip(self):
        self.room.set_engine("paperclip", {"base_url": self.pc_srv.url, "hermes_url": self.hermes_srv.url})
        paperclip_engine.sync_team(self.room)

    def _restart_session(self):
        room_id = self.room.id
        self.db.close()
        self.db = StoreDB(self.home)
        self.room = self.db.rooms[room_id]

    def test_nvidia_catalog_binds_chat_and_execution_before_dispatch(self):
        worker = NvidiaNemotronClient("fixture")
        self.room.set_engine("paperclip", {"base_url": self.pc_srv.url, "hermes_url": self.hermes_srv.url})
        paperclip_engine.set_room_provider(self.room, "nvidia", requested_model="auto")
        with patch.object(worker, "models", return_value=[NVIDIA_DEFAULT_MODEL]):
            paperclip_engine.apply_pending_turn_provider(self.room, hermes_client=worker)
            pc = self.room.d["paperclip"]
            profile = next(p for p in pc["agent_map"].values() if p["role_kind"] == "execute")
            text = f"@{profile['name']} hola"
            message = self.room.human(text)

            def answer(run_id, model, *args, **kwargs):
                self.assertEqual(pc["chat_run"]["route_model"], model)
                return {"run_id": run_id, "state": "completed", "model": model, "text": '{"text":"Hola."}'}

            with patch.object(worker, "chat_completion", side_effect=answer) as chat:
                paperclip_engine.handle_chat_message(self.room, text=text, message_id=message, max_hops=0,
                                                     hermes_client=worker)
                self.assertEqual([call.args[1] for call in chat.call_args_list], [NVIDIA_DEFAULT_MODEL])

            task = paperclip_engine.submit_request(self.room, title="Saludo", criteria=["Editar saludo"],
                                                  path="app.py", hermes_client=worker)["task"]
            task["implementer"]["requested_model"] = NVIDIA_SUPER_MODEL
            with patch.object(worker, "start_run", return_value={"state": "running"}) as start:
                with self.assertRaisesRegex(hermes.HermesError, NVIDIA_SUPER_MODEL):
                    paperclip_engine.run_next_turn(self.room, hermes_client=worker)
                start.assert_not_called()
                self.assertEqual((task["active_run"], task["attempts"]), (None, 0))
                task["implementer"]["requested_model"] = "auto"
                paperclip_engine.resume_task(self.room)
                result = paperclip_engine.run_next_turn(self.room, hermes_client=worker)
                self.assertTrue(result["running"])
                self.assertEqual(start.call_args.args[1], NVIDIA_DEFAULT_MODEL)
                self.assertEqual(task["active_run"]["route_model"], NVIDIA_DEFAULT_MODEL)
                self.assertEqual(task["turn_history"][result["run_id"]]["route_model"], NVIDIA_DEFAULT_MODEL)

    def test_local_nvidia_job_resolves_agent_alias_before_reserving(self):
        self.db.set_api_key("nvidia", "fixture-team", alias="TEAM")
        mid = self.db.member("LocalIA", "backend", "nvidia", "TEAM", NVIDIA_SUPER_MODEL)
        self.room.attach(mid)
        message = self.room.human("Hola")
        with patch.object(NvidiaNemotronClient, "models", autospec=True, return_value=[NVIDIA_DEFAULT_MODEL]) as catalog:
            with self.assertRaisesRegex(hermes.HermesError, NVIDIA_SUPER_MODEL):
                runtime.proposal(self.room, mid=mid, reply=message)
            self.assertIsNone(self.room.d["job"])
            self.assertEqual(self.room.d["reserved"], 0)
            self.db.members[mid]["model"] = "auto"
            job = runtime.proposal(self.room, mid=mid, reply=message)
            self.assertEqual((job["alias"], job["model"], job["model_candidates"]),
                             ("TEAM", NVIDIA_DEFAULT_MODEL, [NVIDIA_DEFAULT_MODEL]))
            self.assertNotIn("fixture-team", str(job))
            self.assertTrue(all(call.args[0].api_key == "fixture-team" for call in catalog.call_args_list))

    def test_two_missing_receipts_after_restart_keep_unknown_dispatch(self):
        self._enable_paperclip()
        paperclip_engine.submit_request(self.room, title="Saludo", criteria=["Editar saludo"], path="app.py")
        executor = Mock(base_url=self.hermes_srv.url)
        executor.start_run.side_effect = hermes.HermesError("timeout", "timeout")
        first = paperclip_engine.run_next_turn(self.room, hermes_client=executor)
        run_id = first["run_id"]
        record = first["task"]["turn_history"][run_id]
        self.assertEqual((record["phase"], record["provider"], record["sha"]), ("execute", "openai", self.base_sha))
        self.assertTrue(record["budget"] and record["route_model"] and record["strategy"])
        self._restart_session()
        coordinator = Mock(base_url=self.pc_srv.url)
        coordinator.get_run.side_effect = paperclip.PaperclipError("not_found", "missing")
        executor.get_run.side_effect = hermes.HermesError("not_found", "missing")
        changed = Mock(base_url="http://127.0.0.1:10001")
        switched = paperclip_engine.reconcile(self.room, paperclip_client=coordinator, hermes_client=changed)
        self.assertEqual(switched["status"], "uncertain")
        changed.get_run.assert_not_called()
        coordinator.get_run.assert_not_called()
        for _ in range(2):
            res = paperclip_engine.reconcile(self.room, paperclip_client=coordinator, hermes_client=executor)
            self.assertEqual(res["status"], "uncertain")
            self.assertEqual(res["task"]["active_run"]["run_id"], run_id)
            with self.assertRaises(ValueError):
                paperclip_engine.run_next_turn(self.room, hermes_client=executor)
        executor.start_run.assert_called_once()

    def test_checkpoint_recovers_exact_commit_after_crash_before_or_after_ref_update(self):
        for after_publish in (False, True):
            with self.subTest(after_publish=after_publish):
                self._enable_paperclip()
                opened = paperclip_engine.submit_request(self.room, title="Saludo", criteria=["Editar saludo"], path="app.py")
                task = opened["task"]
                self.hermes_srv.next_response = {"state": "completed", "finish_reason": "stop",
                    "text": json.dumps({"path": "app.py", "base_sha": self.base_sha,
                                        "edits": [{"search": "'hola '", "replace": "'Hola '"}]}),
                    "usage": {"total_tokens": 12}}
                real_apply = paperclip_engine.execute_patch_locally

                def stop_at_boundary(*args, **kwargs):
                    if not after_publish:
                        persist = kwargs["checkpoint"]
                        def before_publish(data):
                            persist(data)
                            raise SystemExit("simulated close")
                        kwargs["checkpoint"] = before_publish
                    real_apply(*args, **kwargs)
                    raise SystemExit("simulated close")

                with patch.object(paperclip_engine, "execute_patch_locally", side_effect=stop_at_boundary):
                    with self.assertRaises(SystemExit):
                        paperclip_engine.run_next_turn(self.room)
                pending = self.room.d["paperclip"]["turn_receipt"]
                expected_sha = pending["candidate"]["sha"]
                run_id = pending["run_id"]
                self._restart_session()
                with patch.object(paperclip_engine, "execute_patch_locally", side_effect=AssertionError("second commit")):
                    recovered = paperclip_engine.reconcile(self.room)
                self.assertEqual(recovered["delivery"]["sha"], expected_sha)
                self.assertEqual(git(self.repo, "rev-parse", task["branch_ref"]), expected_sha)
                late = paperclip_engine.ingest_run_result(self.room, run_id, {"text": "duplicate"})
                self.assertEqual(late["reason"], "duplicate")
                self.assertEqual(len(recovered["task"]["deliveries"]), 1)
                self.assertEqual(recovered["task"]["turn_history"][run_id]["state"], "applied")
                paperclip_engine.cancel_task(self.room)
        self.assertEqual(self.hermes_srv.run_calls, 2)

    def test_prepared_turn_and_exhausted_resume_are_idempotent(self):
        self._enable_paperclip()
        task = paperclip_engine.submit_request(self.room, title="Saludo", criteria=["Editar saludo"], path="app.py")["task"]
        with patch.object(paperclip_engine.memory, "build_context_bundle", side_effect=SystemExit("close")):
            with self.assertRaises(SystemExit):
                paperclip_engine.run_next_turn(self.room)
        self._restart_session()
        recovered = paperclip_engine.reconcile(self.room)
        self.assertEqual(recovered["status"], "not_sent")
        task = recovered["task"]
        self.assertEqual(task["attempts"], 0)
        task.update(state="blocked", attempts=2, last_error="Respuesta truncada")
        self.room.save()
        for _ in range(2):
            self.assertEqual(paperclip_engine.resume_task(self.room)["reason"], "exhausted")
        self.assertEqual(self.hermes_srv.run_calls, 0)

    def test_legacy_truncated_creation_changes_strategy_only_once(self):
        self._enable_paperclip()
        task = paperclip_engine.submit_request(self.room, title="Juego", criteria=["Controles"],
                                               path="coche.html", create_path=True)["task"]
        task.update(state="blocked", attempts=6, max_attempts=2, last_error="Respuesta truncada por límite de salida.")
        self.room.save()
        self._restart_session()
        resumed = paperclip_engine.resume_task(self.room)
        task = resumed["task"]
        self.assertTrue(resumed["resumed"])
        self.assertEqual((task["creation_stage"], task["attempts"]), ("minimal", 0))
        self.assertEqual(task["strategy_changes"][0]["previous_attempts"], 6)
        self.assertTrue(paperclip_engine.resume_task(self.room)["duplicate"])
        task.update(state="blocked", attempts=2)
        self.assertEqual(paperclip_engine.resume_task(self.room)["reason"], "exhausted")
        self.assertEqual(len(task["strategy_changes"]), 1)
        self.assertEqual(self.hermes_srv.run_calls, 0)

    def test_rate_limit_deadline_survives_restart_and_manual_resume(self):
        self._enable_paperclip()
        paperclip_engine.submit_request(self.room, title="Saludo", criteria=["Editar saludo"], path="app.py")
        executor = Mock(base_url=self.hermes_srv.url)
        limit = hermes.HermesError("quota", "Espera 120 segundos", status=429)
        limit.retry_after = 120
        executor.start_run.side_effect = limit
        waiting = paperclip_engine.run_next_turn(self.room, hermes_client=executor)
        self.assertTrue(waiting["waiting"])
        self._restart_session()
        self.assertEqual(paperclip_engine.resume_task(self.room)["reason"], "rate_limited")
        second = paperclip_engine.run_next_turn(self.room, hermes_client=executor)
        self.assertEqual(second["retry_after_until"], waiting["retry_after_until"])
        executor.start_run.assert_called_once()

    def test_delivery_is_visible_before_remote_evidence_sync_and_survives_restart(self):
        self._enable_paperclip()
        paperclip_engine.submit_request(self.room, title="Saludo", criteria=["Editar saludo"], path="app.py")
        self.hermes_srv.next_response = {"state": "completed", "finish_reason": "stop",
            "text": json.dumps({"path": "app.py", "base_sha": self.base_sha,
                                "edits": [{"search": "'hola '", "replace": "'Hola '"}]})}
        coordinator = paperclip_engine.make_clients(self.room)[0]
        with patch.object(coordinator, "update_issue", side_effect=paperclip.PaperclipError("connection", "sin red")):
            result = paperclip_engine.run_next_turn(self.room, paperclip_client=coordinator)
        self.assertTrue(result["accepted"] and result["paperclip_sync_pending"])
        sha = result["delivery"]["sha"]
        self.assertTrue(any((ev.get("evidence") or {}).get("sha") == sha for ev in self.room.events(100)))
        self._restart_session()
        pc = self.room.d["paperclip"]
        self.assertEqual(len(pc["run_outbox"]), 2)
        with patch("dotchat.paperclip_engine.time.time", return_value=time.time() + 120):
            paperclip_engine.reconcile(self.room)
        self.assertFalse(pc["run_outbox"])
        self.assertEqual(self.hermes_srv.run_calls, 1)
        self.assertEqual(self.pc_srv.issues[pc["active_task"]["issue_id"]]["head_sha"], sha)
        self.assertEqual(sum(c.get("evidence", {}).get("sha") == sha for c in self.pc_srv.comments), 1)

    # --- Fase 0: Backup/Restore, Engine Switch Guard & Legacy Queue Guard ---

    def test_fase0_backup_restore_and_engine_switch_only_between_tasks(self):
        self.room.human("Mensaje previo al respaldo")
        snap = backup.create_backup(self.db, output_dir=self.base / "backups")
        verified = backup.verify_backup(snap["archive"])
        self.assertTrue(verified["ok"])
        self.assertGreaterEqual(verified["manifest"]["counts"]["events"], 1)

        restore_dir = self.base / "restored-home"
        restored = backup.restore_backup(snap["archive"], restore_dir)
        self.assertTrue(restored["ok"])
        self.assertTrue((restore_dir / "chat.sqlite").is_file())

        # Engine switch works when idle
        self._enable_paperclip()
        self.assertEqual(self.room.engine(), "paperclip")

        # Legacy automation.drive is strictly disabled on paperclip rooms
        self.assertFalse(automation.drive(None, self.room))

        # Start a Paperclip task -> switching engine MUST be blocked with a clear reason
        paperclip_engine.submit_request(self.room, title="Mejorar saludo", criteria=["Usar exclamación"], path="app.py", request_id="eng-1")
        with self.assertRaises(ValueError) as caught:
            self.room.set_engine("dotkit")
        self.assertIn("Paperclip", str(caught.exception))

        # Cancel task -> switching back to dotkit between tasks succeeds & preserves history!
        paperclip_engine.cancel_task(self.room, reason="Prueba de vuelta atrás")
        ev_count_before = len(self.room.events(200))
        self.room.set_engine("dotkit")
        self.assertEqual(self.room.engine(), "dotkit")
        self.assertGreater(len(self.room.events(200)), ev_count_before)

    # --- Fase 1: Hermes Verify, Per-Run Isolation & Negative Permission Tests ---

    def test_fase1_hermes_verify_and_strict_profile_isolation(self):
        hclient = hermes.HermesClient(self.hermes_srv.url, self.hermes_srv.api_key)
        info = hclient.verify(required_model="gpt-6.2-sol", required_tools=["read_only", "propose_patch"])
        self.assertTrue(info["ok"])
        self.assertEqual(info["session_key_strategy"], "run")
        self.assertTrue(info["kanban_disabled"])

        # Public URL rejected for Hermes
        with self.assertRaises(hermes.HermesError):
            hermes.validate_private_hermes_url("https://hermes.public-example.com")

        # Reviewer/advisor strictly read-only: cannot propose patch, write or exec
        rev_policy = hermes.profile_policy("review", "verify", allowed_paths=["app.py"])
        with self.assertRaises(hermes.HermesError):
            hermes.assert_profile_permissions(rev_policy, "propose_patch", "app.py")
        with self.assertRaises(hermes.HermesError):
            hermes.assert_profile_permissions(rev_policy, "write", "app.py")
        with self.assertRaises(hermes.HermesError):
            hermes.assert_profile_permissions(rev_policy, "exec")

        # Implementer cannot touch out-of-scope file or exec commands
        imp_policy = hermes.profile_policy("developer", "execute", allowed_paths=["app.py"])
        self.assertTrue(hermes.assert_profile_permissions(imp_policy, "propose_patch", "app.py"))
        with self.assertRaises(hermes.HermesError):
            hermes.assert_profile_permissions(imp_policy, "propose_patch", "other.py")
        with self.assertRaises(hermes.HermesError):
            hermes.assert_profile_permissions(imp_policy, "exec")

        # Paperclip adapter config enforces official hermes_gateway + concurrency 1 + sessionKeyStrategy=run
        cfg = paperclip.hermes_gateway_adapter_config(self.hermes_srv.url, "gpt-6.2-sol", imp_policy, concurrency=1)
        self.assertEqual(cfg["adapterType"], "hermes_gateway")
        self.assertEqual(cfg["adapterConfig"]["sessionKeyStrategy"], "run")
        self.assertTrue(cfg["adapterConfig"]["kanbanDisabled"])
        self.assertEqual(cfg["adapterConfig"]["concurrency"], 1)

    def test_streaming_fast_path_reports_deltas_and_cumulative_text(self):
        self.hermes_srv.stream_chunks = ["Hola", " de", " nuevo."]
        client = hermes.HermesClient(self.hermes_srv.url, self.hermes_srv.api_key)
        deltas = []
        result = client.chat_completion("chat-test", "gpt-6.2-sol", [{"role": "user", "content": "Saluda"}],
                                        toolsets=[], on_delta=lambda delta, text: deltas.append((delta, text)))
        self.assertEqual(deltas, [("Hola", "Hola"), (" de", "Hola de"), (" nuevo.", "Hola de nuevo.")])
        self.assertEqual(result["text"], "Hola de nuevo.")
        self.assertEqual(result["usage"]["total_tokens"], 20)
        self.assertEqual(self.hermes_srv.stream_calls[0]["toolsets"], [])
        self.assertEqual(self.hermes_srv.run_calls, 0)

    def test_multifile_smoke_gates_review_and_preview_shows_only_the_validated_bundle(self):
        self._enable_paperclip()
        paths = ["prototype.html", "screen.css", "main.js"]
        task = paperclip_engine.submit_request(self.room, title="Prototipo", criteria=["Mostrar el saludo"],
                                               path=paths[0], extra_paths=paths[1:], prototype=True,
                                               request_id="preview-bundle")["task"]
        changes = [{"path": "prototype.html", "content": '<link rel="stylesheet" href="screen.css"><h1>Vista de entrega</h1>'
                    '<script defer src="main.js"></script><a href="https://example.invalid">Enlace</a>'
                    '<meta http-equiv="refresh" content="0; url=https://example.invalid/">'},
                   {"path": "screen.css", "content": "h1 {color: green}"},
                   {"path": "main.js", "content": "const = broken;"}]
        before = preview.preview_data(self.room, "main")
        self.assertEqual(before["origin"], "target")
        self.assertNotIn(paths[0], {f["path"] for f in before["files"]})
        self.hermes_srv.next_response = {"state": "completed", "finish_reason": "stop",
                                         "text": json.dumps({"text": "Vista lista", "base_sha": self.base_sha, "changes": changes})}
        if shutil.which("node"):
            rejected = paperclip_engine.run_next_turn(self.room)
            self.assertFalse(rejected["accepted"])
            self.assertEqual(task["phase"], "execute")
            self.assertEqual(task["head_sha"], self.base_sha)
            self.assertFalse(git(self.repo, "for-each-ref", "--format=%(objectname)", task["branch_ref"]))

        changes[2]["content"] = "document.querySelector('h1').dataset.ready = 'true';"
        self.hermes_srv.next_response["text"] = json.dumps({"text": "Vista lista", "base_sha": self.base_sha, "changes": changes})
        accepted = paperclip_engine.run_next_turn(self.room)
        self.assertTrue(accepted["accepted"])
        self.assertEqual(accepted["task"]["phase"], "verify")
        self.assertEqual(set(accepted["delivery"]["paths"]), set(paths))
        self.assertTrue(accepted["delivery"]["tests"]["ok"])
        self.assertFalse((self.repo / paths[0]).exists())
        catalog = preview.preview_data(self.room, "main")
        self.assertEqual((catalog["origin"], catalog["entry"]), ("delivery", paths[0]))
        self.assertEqual(catalog["sha"], accepted["delivery"]["sha"])
        self.assertTrue(preview.preview_data(self.room, "main", revision=before["sha"], origin="target", path=paths[0])["refresh"])
        rendered = preview.preview_data(self.room, "main", revision=catalog["sha"], origin=catalog["origin"], path=paths[0])["html"]
        self.assertIn("Content-Security-Policy", rendered)
        self.assertIn("h1 {color: green}", rendered)
        self.assertIn("dataset.ready", rendered)
        self.assertNotIn("https://example.invalid", rendered)

    # --- Acceptance Criterion 1: Chat + MiDot.py Bridge Same Request ID -> 1 Task, 1 Turn, 1 Delivery ---

    def test_acceptance_1_chat_and_midot_same_id_deduplicate_to_one_task(self):
        self._enable_paperclip()
        # Submit from chat with request_id="REQ-42"
        r1 = paperclip_engine.submit_request(
            self.room,
            title="Añadir exclamación en greet",
            criteria=["Mantener prefijo hola"],
            path="app.py",
            request_id="REQ-42",
            source_channel="chat",
        )
        self.assertFalse(r1["duplicate"])
        self.assertFalse(r1["queued"])

        # Enable MiDot channel on temporary LINKS dir and send SAME request_id via dot_link.run
        old_links = dot_link.LINKS
        dot_link.LINKS = self.base / "channels"
        try:
            self.db.close()
            dot_link.enable(self.home, self.room.id, self.repo, "main")
            r2 = dot_link.run("encargar", "#app.py Añadir exclamación en greet", self.room.id, request_id="REQ-42")
            self.assertTrue(r2["duplicado"])
            self.assertEqual(len(self.pc_srv.issues), 1)
            # Re-open db and verify a DIFFERENT request while active goes to waiting queue (no parallel execution)
            self.db = StoreDB(self.home)
            self.room = self.db.rooms[self.room.id]
            r3 = paperclip_engine.submit_request(
                self.room,
                title="Otra mejora distinta",
                criteria=["Otro criterio"],
                path="other.py",
                request_id="REQ-99",
            )
            self.assertTrue(r3["queued"])
            self.assertEqual(len(self.pc_srv.issues), 1)
        finally:
            dot_link.LINKS = old_links

    # --- Acceptance Criterion 2 + Pilot Disconnect Bug ---

    def test_acceptance_2_disconnect_recovery_without_repeating_work_and_pilot_stream_fix(self):
        self._enable_paperclip()
        paperclip_engine.submit_request(self.room, title="Mejorar saludo", criteria=["Devolver saludo"], path="app.py", request_id="disc-1")

        # Configure Hermes to complete run internally, then abruptly drop the TCP socket!
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Añadido signo de exclamación al saludo.",
                "path": "app.py",
                "base_sha": self.base_sha,
                "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola ' + name + '!'"}],
            }),
            "usage": {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80, "cost_usd": 0.004},
        }
        self.hermes_srv.drop_after_store = True

        res = paperclip_engine.run_next_turn(self.room)
        self.assertTrue(res.get("uncertain"))
        self.assertEqual(self.hermes_srv.run_calls, 1)

        # Calling run_next_turn while uncertain MUST be blocked (no duplicate work!)
        with self.assertRaises(ValueError):
            paperclip_engine.run_next_turn(self.room)
        self.assertEqual(self.hermes_srv.run_calls, 1)

        # Reconcile recovers the EXACT same completed result once, without calling POST /v1/runs again
        rec = paperclip_engine.reconcile(self.room)
        self.assertTrue(rec.get("accepted"))
        self.assertEqual(self.hermes_srv.run_calls, 1)
        self.assertEqual(self.room.d["paperclip"]["active_task"]["phase"], "verify")
        # Confirm per-run X-Hermes-Session-Key header was sent
        self.assertTrue(all(k.startswith("paperclip:run:") for k in self.hermes_srv.seen_session_keys))

        # Pilot bug verification directly in dotchat.providers._read_stream:
        # Case A: Disconnect AFTER Vega sent finish_reason="stop" with valid proposal -> recovered, not empty, not discarded!
        def stream_drops_after_stop():
            yield b'data: {"choices":[{"delta":{"content":"{\\"text\\":\\"Propuesta de Vega\\"}"}}]}\n'
            yield b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n'
            raise IncompleteRead(b"")

        recovered = providers._read_stream(stream_drops_after_stop(), "openai", "gpt-5", None)
        self.assertEqual(recovered["text"], '{"text":"Propuesta de Vega"}')
        self.assertTrue(recovered.get("partial_usage"))

        # Case B: Disconnect mid-stream BEFORE finish_reason -> raises interrupted WITH started=True (no retry/empty delivery)
        def stream_drops_midway():
            yield b'data: {"choices":[{"delta":{"content":"{\\"text\\":\\"parcial"}}]}\n'
            raise IncompleteRead(b"")

        with self.assertRaises(providers.ProviderFailure) as caught:
            providers._read_stream(stream_drops_midway(), "openai", "gpt-5", None)
        self.assertEqual(caught.exception.kind, "interrupted")
        self.assertTrue(caught.exception.started)

    # --- Acceptance Criterion 3: Patch Outside Scope or Stale Base Rejected Before Writing ---

    def test_acceptance_3_out_of_scope_or_stale_base_patch_rejected_before_write(self):
        self._enable_paperclip()
        paperclip_engine.submit_request(self.room, title="Editar app.py", criteria=["Solo app.py"], path="app.py", request_id="scope-1")

        # Attempt 1: Patch targets unauthorized file other.py -> rejected before writing
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Intento fuera de alcance",
                "path": "other.py",
                "base_sha": self.base_sha,
                "edits": [{"search": "VALUE = 1", "replace": "VALUE = 2"}],
            }),
            "usage": {"total_tokens": 30, "cost_usd": 0.001},
        }
        r_scope = paperclip_engine.run_next_turn(self.room)
        self.assertFalse(r_scope["accepted"])
        self.assertEqual(r_scope["reason"], "patch_rejected")
        # Branch ref must NOT have been created
        branch_ref = self.room.d["paperclip"]["active_task"]["branch_ref"]
        with self.assertRaises(ValueError):
            git(self.repo, "rev-parse", "--verify", branch_ref)

        # Resume and attempt 2: Patch targets older base_sha -> rejected before writing
        paperclip_engine.resume_task(self.room)
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Parche sobre base obsoleta",
                "path": "app.py",
                "base_sha": "0" * 40,
                "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola ' + name + '!'"}],
            }),
            "usage": {"total_tokens": 30, "cost_usd": 0.001},
        }
        r_base = paperclip_engine.run_next_turn(self.room)
        self.assertFalse(r_base["accepted"])
        self.assertEqual(r_base["reason"], "stale_base")

        # Also test standalone CLI validate-patch directly
        cli_res = dotkit_cli.dispatch(
            self.repo,
            "validate-patch",
            {
                "base_sha": self.base_sha,
                "path": "app.py",
                "allowed_paths": ["app.py"],
                "payload": {"edits": [{"search": "return 'hola ' + name", "replace": "return 'hola ' + name + '!'"}]},
                "test_command": [sys.executable, "-m", "unittest", "test_app.py"],
            },
        )
        self.assertTrue(cli_res["tests"]["ok"])

    # --- Acceptance Criterion 4: Rejection, Correction, Same Reviewer, Only Latest Approval Counts ---

    def test_acceptance_4_rejection_correction_same_reviewer_and_latest_approval(self):
        self._enable_paperclip()
        paperclip_engine.submit_request(self.room, title="Mejorar saludo", criteria=["Terminar en !"], path="app.py", request_id="rev-1")
        initial_reviewer = self.room.d["paperclip"]["active_task"]["reviewer"]["agent_id"]

        # Delivery v1
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Primera versión sin exclamación",
                "path": "app.py",
                "base_sha": self.base_sha,
                "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola, ' + name"}],
            }),
            "usage": {"total_tokens": 40, "cost_usd": 0.002},
        }
        d1 = paperclip_engine.run_next_turn(self.room, test_command=[sys.executable, "-m", "unittest", "test_app.py"])
        sha_v1 = d1["delivery"]["sha"]

        # Review v1 -> reject
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "decision": "reject",
                "sha": sha_v1,
                "criterion": "Terminar en !",
                "text": "Falta el signo de exclamación al final.",
            }),
            "usage": {"total_tokens": 35, "cost_usd": 0.002},
        }
        rev1 = paperclip_engine.run_next_turn(self.room)
        self.assertEqual(rev1["decision"], "reject")
        self.assertEqual(self.room.d["paperclip"]["active_task"]["reviewer"]["agent_id"], initial_reviewer)
        self.assertEqual(self.room.d["paperclip"]["active_task"]["phase"], "execute")

        # Delivery v2 (correction)
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Segunda versión con exclamación",
                "path": "app.py",
                "base_sha": sha_v1,
                "edits": [{"search": "return 'hola, ' + name", "replace": "return 'hola, ' + name + '!'"}],
            }),
            "usage": {"total_tokens": 42, "cost_usd": 0.002},
        }
        d2 = paperclip_engine.run_next_turn(self.room, test_command=[sys.executable, "-m", "unittest", "test_app.py"])
        sha_v2 = d2["delivery"]["sha"]

        # Trying to approve stale sha_v1 MUST fail!
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({"decision": "approve", "sha": sha_v1, "text": "Apruebo v1 antigua"}),
            "usage": {"total_tokens": 20, "cost_usd": 0.001},
        }
        bad_rev = paperclip_engine.run_next_turn(self.room)
        self.assertFalse(bad_rev["accepted"])
        self.assertEqual(bad_rev["reason"], "invalid_review")

        # Resume and approve latest sha_v2 with same reviewer
        paperclip_engine.resume_task(self.room)
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({"decision": "approve", "sha": sha_v2, "text": "Cumple el criterio y pasan las pruebas."}),
            "usage": {"total_tokens": 25, "cost_usd": 0.001},
        }
        good_rev = paperclip_engine.run_next_turn(self.room)
        self.assertTrue(good_rev["accepted"])
        self.assertEqual(good_rev["decision"], "approve")
        self.assertEqual(good_rev["approval"]["reviewer_id"], initial_reviewer)
        self.assertEqual(good_rev["approval"]["sha"], sha_v2)
        task = self.room.d["paperclip"]["active_task"]
        other = git(self.repo, "commit-tree", git(self.repo, "rev-parse", sha_v2 + "^{tree}"),
                    "-p", sha_v2, "-m", "Otro commit tras el dictamen")
        git(self.repo, "update-ref", task["branch_ref"], other, sha_v2)
        drift = paperclip_engine.integrate_delivery(self.room, sha_v2)
        self.assertFalse(drift["integrated"])
        self.assertEqual(task["approved_sha"], "")
        self.assertEqual(git(self.repo, "rev-parse", "main"), self.base_sha)

    # --- Acceptance Criterion 5: Stop/Cancel + Late Revoked Result Never Touches Branch ---

    def test_acceptance_5_stop_cancel_revokes_late_result(self):
        self._enable_paperclip()
        paperclip_engine.submit_request(self.room, title="Cambio cancelable", criteria=["Criterio"], path="app.py", request_id="can-1")

        # Hermes starts async running execution
        self.hermes_srv.next_response = {"state": "running"}
        started = paperclip_engine.run_next_turn(self.room)
        self.assertTrue(started.get("running"))
        run_id = started["run_id"]

        # Pause revokes run_id and cancels remotely
        paused = paperclip_engine.pause_task(self.room, reason="Detener prueba")
        self.assertEqual(paused["revoked_run"], run_id)
        self.assertIn(run_id, self.hermes_srv.cancelled)

        # Late result arrives for the revoked run -> MUST be rejected and NEVER write to Git branch!
        late = paperclip_engine.ingest_run_result(
            self.room,
            run_id,
            {
                "state": "completed",
                "finish_reason": "stop",
                "text": json.dumps({
                    "text": "Entrega tardía",
                    "path": "app.py",
                    "base_sha": self.base_sha,
                    "edits": [{"search": "return 'hola ' + name", "replace": "return 'TARDIO ' + name"}],
                }),
            },
        )
        self.assertFalse(late["accepted"])
        self.assertEqual(late["reason"], "revoked")
        branch_ref = self.room.d["paperclip"]["active_task"]["branch_ref"]
        with self.assertRaises(ValueError):
            git(self.repo, "rev-parse", "--verify", branch_ref)

        # Cancel archives cleanly and frees queue
        cancelled = paperclip_engine.cancel_task(self.room, reason="Archivar prueba")
        self.assertTrue(cancelled["cancelled"])
        self.assertIsNone(self.room.d["paperclip"]["active_task"])
        self.assertEqual(len(self.room.d["paperclip"]["history"]), 1)

    # --- Fase 3 + Acceptance Criterion 6: Onboarding Approval, Specialist, Deduplicated Spend & Partial Coverage ---

    def test_acceptance_6_onboarding_specialist_deduplicated_spend_and_status_separation(self):
        self.pc_srv.require_onboarding_approval = True
        self.room.set_engine("paperclip", {"base_url": self.pc_srv.url, "hermes_url": self.hermes_srv.url})
        synced = paperclip_engine.sync_team(self.room)
        self.assertTrue(len(synced["pending_approvals"]) > 0)
        self.assertFalse(any((e.get("evidence") or {}).get("kind") == "team_join" for e in self.room.events()))

        # Submitting before onboarding approval is blocked clearly
        with self.assertRaises(ValueError):
            paperclip_engine.submit_request(self.room, title="X", criteria=["C"], path="app.py", request_id="onb-1")

        # Single-step onboarding approval unlocks team
        paperclip_engine.approve_pending_onboarding(self.room)
        welcomed = {e["author"] for e in self.room.events() if (e.get("evidence") or {}).get("kind") == "team_join"}
        self.assertEqual(welcomed, {p["name"] for p in synced["profiles"]})
        paperclip_engine.submit_request(self.room, title="Persistencia", criteria=["Revisar"], path="app.py", request_id="onb-1")

        # On-demand read-only specialist runs once, answers, terminates, defers permanent admission
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": "Usa transacciones explícitas y pragma integrity_check.",
            "usage": {"total_tokens": 60, "cost_usd": 0.005},
        }
        sp = paperclip_engine.consult_specialist(
            self.room,
            skill="SQLite",
            reason="Fallo de persistencia",
            question="¿Cómo validar integridad?",
            evidence_text="sqlite3.DatabaseError: malformed",
            persistent=True,
        )
        self.assertEqual(sp["state"], "terminated")
        self.assertTrue(sp["read_only"])
        self.assertEqual(len(self.room.d["paperclip"]["pending_permanent_specialists"]), 1)

        # Deduplicated spend: calling record_run_cost twice for the SAME run_id sums cost ONCE!
        paperclip_engine.record_run_cost(self.room, "run-dedup-1", {"total_tokens": 100, "cost_usd": 0.01}, model="gpt-5")
        paperclip_engine.record_run_cost(self.room, "run-dedup-1", {"total_tokens": 100, "cost_usd": 0.01}, model="gpt-5")
        # Missing usage/cost marks partial coverage
        paperclip_engine.record_run_cost(self.room, "run-partial-1", {}, model="unknown-local")

        view = paperclip_engine.status_view(self.room)
        self.assertAlmostEqual(view["spend"]["usd"], 0.015, places=5)
        self.assertTrue(view["spend"]["partial_coverage"])
        self.assertTrue(view["spend"]["internal_cap_disabled"])
        self.assertGreater(len(view["available_profiles"]), 0)
        self.assertGreaterEqual(len(view["task_participants"]), 2)
        self.assertEqual(view["active_execution"]["phase"], "execute")

    # --- Fase 4 & 5 + Acceptance Criterion 7: Verified Integration, Squash Recheck, Pairing, Cache Rebuild & Rollback ---

    def test_acceptance_7_integration_squash_recheck_pairing_rebuild_and_rollback(self):
        self._enable_paperclip()

        # External experimental pairing rejects HTTP, accepts HTTPS + handshake while Hermes stays private
        with self.assertRaises(ValueError):
            paperclip_engine.configure_external_pairing(self.room, public_paperclip_url="http://public.example.com")
        pairing = paperclip_engine.configure_external_pairing(self.room, public_paperclip_url="https://paperclip.example.com")
        self.assertTrue(pairing["enabled"])
        self.assertTrue(pairing["hermes_private"])
        self.assertEqual(len(self.pc_srv.pairing_tests), 1)

        # Full cycle: submit -> execute -> approve -> PR check separation -> integrate -> verify!
        self.db.set_github_push_grant(self.room.d["common"], repo="sol/demo", login="sol")
        paperclip_engine.submit_request(self.room, title="Saludo final", criteria=["Pasan pruebas"], path="app.py", request_id="int-1")
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({
                "text": "Cambio limpio en greet",
                "path": "app.py",
                "base_sha": self.base_sha,
                "edits": [{"search": "return 'hola ' + name", "replace": "return 'hola ' + name + '!'"}],
            }),
            "usage": {"total_tokens": 50, "cost_usd": 0.003},
        }
        d1 = paperclip_engine.run_next_turn(self.room, test_command=[sys.executable, "-m", "unittest", "test_app.py"])
        sha1 = d1["delivery"]["sha"]

        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({"decision": "approve", "sha": sha1, "text": "Aprobado"}),
            "usage": {"total_tokens": 25, "cost_usd": 0.001},
        }
        paperclip_engine.run_next_turn(self.room)

        # GitHub PR gate pending keeps technical approval separate from merge
        gated = paperclip_engine.integrate_delivery(self.room, sha1, github_pr_checks_pending=True)
        self.assertFalse(gated["integrated"])
        self.assertEqual(gated["state"], "awaiting_pr_checks")
        self.assertFalse(self.room.d.get("github_deliveries"))

        # Simulate diverged squash on main -> verify_integration catches it & reopens review automatically!
        (self.repo / "app.py").write_text("def greet(name):\n    return 'DIVERGIDO ' + name\n", encoding="utf-8")
        git(self.repo, "add", "app.py")
        git(self.repo, "commit", "-m", "diverged squash")
        reopened = paperclip_engine.integrate_delivery(
            self.room,
            sha1,
            perform_local_ff=False,
            test_command=[sys.executable, "-m", "unittest", "test_app.py"],
        )
        self.assertFalse(reopened["integrated"])
        self.assertTrue(reopened["reopened"])
        self.assertEqual(self.room.d["paperclip"]["active_task"]["phase"], "verify")

        # Reset main back to base_sha, re-approve and perform verified fast-forward integration!
        git(self.repo, "reset", "--hard", self.base_sha)
        self.room.d["paperclip"]["active_task"]["state"] = "ready"
        self.hermes_srv.next_response = {
            "state": "completed",
            "finish_reason": "stop",
            "text": json.dumps({"decision": "approve", "sha": sha1, "text": "Reaprobado"}),
            "usage": {"total_tokens": 20, "cost_usd": 0.001},
        }
        paperclip_engine.run_next_turn(self.room)
        integrated = paperclip_engine.integrate_delivery(
            self.room,
            sha1,
            test_command=[sys.executable, "-m", "unittest", "test_app.py"],
        )
        self.assertTrue(integrated["integrated"])
        queued, = self.room.d["github_deliveries"]
        self.assertEqual(queued["sha"], sha1)
        self.assertEqual(queued["writers"], [integrated["closed_task"]["implementer"]["name"]])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), sha1)
        self.assertIn("return 'hola ' + name + '!'", (self.repo / "app.py").read_text(encoding="utf-8"))

        # Rebuild local cache from Paperclip + Git
        rebuilt = paperclip_engine.rebuild_cache(self.room)
        self.assertTrue(rebuilt["rebuilt"])
        self.assertEqual(rebuilt["history_count"], 1)

        # Rollback to dotkit engine between tasks preserves all history
        self.room.set_engine("dotkit")
        self.assertEqual(self.room.engine(), "dotkit")
        self.assertTrue(any(e.get("evidence", {}).get("kind") == "integration" for e in self.room.events(200)))

    def test_webapp_http_endpoints_for_engine_backup_and_paperclip(self):
        import urllib.request
        backend = webapp.ChatBackend(self.db, initial_repo=self.repo, auto_shutdown=False)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), webapp.make_handler(backend, lambda tok: "<html>ok</html>"))
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base_url = f"http://127.0.0.1:{srv.server_address[1]}"

        def post(path, payload):
            req = urllib.request.Request(
                base_url + path,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-DotChat-Token": backend.token},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))

        try:
            # 1. Connection test for Paperclip & Hermes
            pc_ping = post("/api/connections/test", {"provider": "paperclip", "custom_url": self.pc_srv.url})
            self.assertTrue(pc_ping["ok"])
            hm_ping = post("/api/connections/test", {"provider": "hermes", "custom_url": self.hermes_srv.url, "api_key": self.hermes_srv.api_key})
            self.assertTrue(hm_ping["ok"])

            # 2. Backup create + verify over HTTP
            bak = post("/api/backup/create", {"output_dir": str(self.base / "http-backups")})
            self.assertTrue(bak["ok"])
            ver = post("/api/backup/verify", {"archive_path": bak["archive"]})
            self.assertTrue(ver["ok"])

            # 3. Switch engine -> health -> sync -> submit over HTTP
            sw = post("/api/engine", {"room_id": self.room.id, "engine": "paperclip",
                                      "config": {"base_url": self.pc_srv.url, "hermes_url": self.hermes_srv.url}})
            self.assertEqual(sw["room"]["engine"], "paperclip")
            hl = post("/api/paperclip/health", {"room_id": self.room.id})
            self.assertTrue(hl["health"]["ok"])
            sy = post("/api/paperclip/sync", {"room_id": self.room.id})
            self.assertTrue(sy["room"]["paperclip"]["team_synced"])
            sb = post("/api/paperclip/submit", {"room_id": self.room.id, "title": "HTTP req", "path": "app.py", "request_id": "http-1"})
            self.assertFalse(sb["result"]["duplicate"])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
