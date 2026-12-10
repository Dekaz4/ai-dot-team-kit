"""HTTP contract of the installed Paperclip issue API, exercised without a real company."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
import uuid

from dotchat.paperclip import PaperclipClient, PaperclipError, hermes_gateway_adapter_config, recording_adapter_config


COMPANY = "00000000-0000-4000-8000-000000000001"
ISSUE = "00000000-0000-4000-8000-000000000002"
IMPLEMENTER = "00000000-0000-4000-8000-000000000003"
REVIEWER = "00000000-0000-4000-8000-000000000004"


class NativeClaimTests(unittest.TestCase):
    def setUp(self):
        state = self.issue = {"id": ISSUE, "status": "todo", "assigneeUserId": "previous-board-owner"}
        self.calls, self.wakeups = [], []
        self.agents, self.comments, self.skipped_wakeups = {}, {}, []
        test = self

        class IssueHandler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, status, data):
                encoded = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def payload(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.calls.append((self.command, self.path, data, self.headers["Idempotency-Key"]))
                return data

            def do_GET(self):
                if self.path == f"/api/companies/{COMPANY}/agents":
                    return self.reply(200, {"items": list(test.agents.values())})
                self.reply(404, {"error": "Not found"})

            def do_POST(self):
                body = self.payload()
                if self.path == f"/api/companies/{COMPANY}/agents":
                    agent = {**body, "id": IMPLEMENTER}
                    test.agents[IMPLEMENTER] = agent
                    return self.reply(201, agent)
                if self.path == f"/api/issues/{ISSUE}/comments":
                    request_id = str(uuid.UUID(body["clientRequestId"]))
                    if request_id in test.comments:
                        return self.reply(200, test.comments[request_id])
                    comment = {"id": request_id, "body": body["body"]}
                    test.comments[request_id] = comment
                    assignee = state.get("assigneeAgentId")
                    if assignee and state["status"] not in ("done", "cancelled"):
                        runtime = test.agents[assignee].get("runtimeConfig") or {}
                        if runtime.get("heartbeat", {}).get("wakeOnDemand", True):
                            test.wakeups.append(assignee)
                        else:
                            test.skipped_wakeups.append(("issue_commented", assignee))
                    return self.reply(201, comment)
                if self.path != f"/api/companies/{COMPANY}/issues":
                    return self.reply(404, {"error": "Native issue API has no /claim or /runs endpoint"})
                if body.get("assigneeAgentId"):
                    test.wakeups.append(body["assigneeAgentId"])
                state.update(body)
                self.reply(201, state)

            def do_PATCH(self):
                body = self.payload()
                if self.path != f"/api/issues/{ISSUE}":
                    return self.reply(404, {"error": "Issue not found"})
                if body.get("deferWakeForGoal") and set(body) != {"assigneeAgentId", "assigneeUserId", "deferWakeForGoal"}:
                    return self.reply(400, {"error": "Deferring the goal wake requires an assignment-only agent handoff"})
                next_agent = body.get("assigneeAgentId", state.get("assigneeAgentId"))
                next_user = body.get("assigneeUserId", state.get("assigneeUserId"))
                if next_agent and next_user:
                    return self.reply(422, {"error": "Issue can only have one assignee"})
                if body.get("status") == "in_progress" and not (next_agent or next_user):
                    return self.reply(422, {"error": "in_progress issues require an assignee"})
                if next_agent and next_agent != state.get("assigneeAgentId") and not body.get("deferWakeForGoal"):
                    test.wakeups.append(next_agent)
                state.update({k: v for k, v in body.items() if k != "deferWakeForGoal"})
                self.reply(200, state)

        server = ThreadingHTTPServer(("127.0.0.1", 0), IssueHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def test_free_turn_assigns_each_phase_and_preserves_owner_through_retries_and_evidence(self):
        client = PaperclipClient(self.url, record_only=True)
        client.create_issue(COMPANY, title="Juego", criteria=["Girar"], path="juego.html", base_sha="a",
                            idempotency_key="new", assignee_id=IMPLEMENTER, reviewer_id=REVIEWER, company_id=COMPANY)
        self.assertNotIn("assigneeAgentId", self.issue)
        client.claim_issue(ISSUE, IMPLEMENTER, "run-1", "execute")
        self.assertEqual(self.issue["assigneeAgentId"], IMPLEMENTER)
        self.assertEqual(self.issue["status"], "in_progress")
        first_keys = [call[-1] for call in self.calls[-2:]]
        client.claim_issue(ISSUE, IMPLEMENTER, "run-1", "execute")
        self.assertEqual([call[-1] for call in self.calls[-2:]], first_keys)
        self.assertEqual(len(set(first_keys)), 2)
        client.start_run(ISSUE, agent_id=IMPLEMENTER, run_id="run-1", phase="execute", idempotency_key="turn-1")
        client.update_issue(ISSUE, {"state": "in_review"}, idempotency_key="evidence-1")
        self.assertEqual(self.issue["assigneeAgentId"], IMPLEMENTER)
        client.claim_issue(ISSUE, REVIEWER, "run-2", "verify")
        self.assertEqual(self.issue["assigneeAgentId"], REVIEWER)
        self.assertEqual(self.issue["status"], "in_review")
        client.update_issue(ISSUE, {"state": "closed"}, idempotency_key="done")
        self.assertEqual(self.issue["assigneeAgentId"], REVIEWER)
        self.assertFalse(any(path.endswith(("/runs", "/claim")) for _, path, _, _ in self.calls))
        self.assertEqual(self.wakeups, [])

    def test_native_fallback_hands_off_an_existing_issue_without_waking_a_second_worker(self):
        client = PaperclipClient(self.url)
        self.issue["assigneeUserId"] = None
        with self.assertRaises(PaperclipError) as rejected:
            client.update_issue(ISSUE, {"status": "in_progress"}, idempotency_key="invalid")
        self.assertEqual(rejected.exception.status, 422)
        client.claim_issue(ISSUE, IMPLEMENTER, "run-1", "execute")
        self.assertEqual((self.issue["assigneeAgentId"], self.issue["status"]), (IMPLEMENTER, "in_progress"))
        self.assertEqual(self.wakeups, [])

    def test_board_comments_are_recorded_once_and_do_not_launch_a_native_worker(self):
        routes = [recording_adapter_config("https://openrouter.ai/api/v1", "fixture:free"),
                  hermes_gateway_adapter_config("http://127.0.0.1:8642", "fixture", {"read_only": False})]
        for adapter in routes:
            with self.subTest(adapter=adapter["adapterType"]):
                self.agents.clear()
                self.comments.clear()
                self.skipped_wakeups.clear()
                client = PaperclipClient(self.url, record_only=adapter["adapterType"] == "process")
                client.sync_agent(COMPANY, {"room_id": "room", "profile_id": "dev", "name": "Brais", **adapter})
                client.claim_issue(ISSUE, IMPLEMENTER, "run-1", "execute")
                comment = dict(author="Brais", body="Cambio revisado", evidence={"kind": "approval"},
                               idempotency_key="cmt:run-1")
                receipt = client.post_comment(ISSUE, **comment)
                retried = client.post_comment(ISSUE, **comment)
                self.assertEqual(receipt["id"], retried["id"])
                self.assertEqual(len(self.comments), 1)
                self.assertEqual(self.skipped_wakeups, [("issue_commented", IMPLEMENTER)])
                self.assertEqual(self.wakeups, [])
