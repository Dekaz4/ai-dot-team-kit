"""Tests for MASTER IA real orchestration, visible agent dialogue, anti-silence & auto-retry."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from dotchat import memory, paperclip_engine as engine
from dotchat.hermes import HermesClient, profile_policy
from dotchat.paperclip import PaperclipClient, PaperclipError
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import MockHermesServer, MockPaperclipServer, _init_git_repo


class MasterOrchestrationFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.home = self.base / "home"
        self.base_sha = _init_git_repo(self.repo)
        self.hermes_srv = MockHermesServer()
        self.pc_srv = MockPaperclipServer()
        self.db = StoreDB(self.home)
        self.db.set_prefs(delegated=True, auto_work=True, autonomous_cycles=3)
        self.room = self.db.register_or_adopt(self.repo, project_name="orch-flow", attach_starter_team=True)
        self.db.set_api_key("paperclip", "", custom_url=self.pc_srv.url)
        self.db.set_api_key("hermes", self.hermes_srv.api_key, custom_url=self.hermes_srv.url)
        self.room.set_engine("paperclip", {"base_url": self.pc_srv.url, "hermes_url": self.hermes_srv.url})
        engine.sync_team(self.room)

    def tearDown(self):
        try:
            self.db.close()
        except Exception:
            pass
        self.hermes_srv.close()
        self.pc_srv.close()
        self.tmp.cleanup()

    def _seed_ideas(self, selected=None):
        idea = {
            "name": "SwipeMicro",
            "audience": "Viajeros diarios",
            "problem": "Fricción para crear microhábitos.",
            "difference": "Deslizar una tarjeta en 2 minutos.",
            "prototype": "Un HTML offline con 3 tarjetas y swipe.",
            "validation": "Recorrer 3 tarjetas sin red.",
        }
        other = {**idea, "name": "ClickCheck", "prototype": "Un comprobador de contraste con 2 inputs."}
        pc = self.room.d["paperclip"]
        ev = self.room.event("MASTER IA", "Ideas listas", coordination=True)
        pc["idea_board"] = {"ideas": [idea, other], "selected": selected, "event_id": ev, "next_question": "" if selected else "¿1 o 2?"}
        self.room.save()
        return pc["idea_board"]

    def test_sigue_continua_reintenta_launch_blocked_prototype_without_monologue(self):
        self._seed_ideas(selected=1)
        for cmd in ("Sigue", "Continúa", "Reintenta", "avanza"):
            self.assertFalse(engine.use_master_reply(self.room, cmd, None), f"{cmd} must not go to reply_as_master")

        # Simulate initial Paperclip disconnect during advance_idea_board
        board = self.room.d["paperclip"]["idea_board"]
        failing_pc = Mock()
        failing_pc.base_url = "http://127.0.0.1:3100"
        failing_pc.find_issue_by_key.side_effect = PaperclipError("connection", "No se pudo conectar con Paperclip.")
        with patch.object(engine, "submit_request", side_effect=PaperclipError("connection", "No se pudo conectar con Paperclip.")):
            res_block = engine.orchestrate_from_chat(self.room, text="Sigue", message_id=self.room.human("Sigue"))
        self.assertEqual(res_block["action"], "prototype_blocked")
        self.assertTrue(board["prototype_retry_pending"])
        self.assertEqual(engine.room_phase(self.room), "prototype_retry_pending")

        # Now Paperclip works again -> typing "Sigue" launches prototype directly without reply_as_master!
        msg_id = self.room.human("Sigue")
        with patch.object(engine, "reply_as_master", side_effect=AssertionError("Must not call reply_as_master")):
            res_ok = engine.orchestrate_from_chat(self.room, text="Sigue", message_id=msg_id)
        self.assertEqual(res_ok["action"], "prototype_submitted")
        self.assertFalse(board.get("prototype_retry_pending"))
        self.assertIsNotNone(board.get("prototype_issue"))
        self.assertIsNotNone(self.room.d["paperclip"]["active_task"])
        self.assertEqual(self.room.d["paperclip"]["active_task"]["path"], "prototype.html")

    def test_background_retry_blocked_prototype_recovers_automatically(self):
        board = self._seed_ideas(selected=1)
        board["prototype_retry_pending"] = True
        board["prototype_retry_count"] = 1
        board["prototype_retry_after"] = int(time.time()) - 5
        self.room.save()
        self.assertTrue(engine.retry_blocked_prototype_due(self.room))

        # Recover cleanly once healthy Paperclip client is reachable
        res = engine.retry_blocked_prototype(self.room)
        self.assertTrue(res["retried"])
        self.assertEqual(res["result"]["action"], "prototype_submitted")
        self.assertFalse(board.get("prototype_retry_pending"))
        self.assertEqual(self.room.d["paperclip"]["active_task"]["path"], "prototype.html")

    def test_busca_mejoras_respects_selected_idea_and_visible_debate_after_prototype_exists(self):
        board = self._seed_ideas(selected=1)
        # Case 1: Selected idea without prototype_issue yet -> starts prototype directly WITHOUT re-comparing ideas!
        with patch.object(engine, "consult_specialist", side_effect=AssertionError("Must not re-compare ideas")):
            res = engine.handle_chat_message(self.room, text="Busca mejoras", author="MASTER", message_id=self.room.human("Busca mejoras"))
        self.assertEqual(res["action"], "prototype_submitted")
        self.assertIsNotNone(board.get("prototype_issue"))

        # Complete and commit prototype.html cleanly in repo
        self.room.d["paperclip"]["active_task"] = None
        (self.repo / "prototype.html").write_text("<!doctype html><h1>SwipeMicro</h1>\n", encoding="utf-8")
        from dotchat.gitops import git
        git(self.repo, "add", "prototype.html")
        git(self.repo, "-c", "user.name=Demo", "-c", "user.email=demo@localhost", "commit", "-qm", "Add prototype")
        self.room.save()

        # Case 2: prototype.html now exists -> "Busca mejoras" runs VISIBLE agent-to-agent debate & launches task!
        turns = {"n": 0}
        def debate_proto(body):
            turns["n"] += 1
            if turns["n"] == 1:
                return {"state": "completed", "text": json.dumps({
                    "text": "@Brais Propongo añadir botón de reinicio en prototype.html:1.",
                    "proposal": {"path": "prototype.html", "goal": "Añadir botón de reinicio", "criteria": ["Reinicia la cola de 3 tarjetas"]},
                })}
            return {"state": "completed", "text": json.dumps({
                "stance": "agree",
                "text": "@Vega Web De acuerdo con añadir el reinicio en prototype.html.",
            })}

        self.hermes_srv.next_response = debate_proto
        msg2 = self.room.human("Busca mejoras")
        res2 = engine.handle_chat_message(self.room, text="Busca mejoras", author="MASTER", message_id=msg2, team_discussion=True)
        self.assertGreaterEqual(len(res2["replies"]), 2)
        chat_events = [e for e in self.room.events(30) if e["id"] in [r["event_id"] for r in res2["replies"]]]
        self.assertTrue(chat_events and all(not e.get("internal_coordination") for e in chat_events))
        self.assertEqual(self.room.d["paperclip"]["active_task"]["path"], "prototype.html")

    def test_anti_silence_when_advance_idea_board_engineering_consult_fails(self):
        self._seed_ideas(selected=None)
        hermes_fail = Mock()
        hermes_fail.start_run.side_effect = RuntimeError("Hermes timeout")
        res = engine.advance_idea_board(
            self.room,
            message_id=self.room.human("Elige tú"),
            choose_only=True,
            hermes_client=hermes_fail,
        )
        self.assertEqual(res["action"], "idea_selected")
        events = self.room.events(20)
        kinds = [(e.get("evidence") or {}).get("kind") for e in events]
        self.assertIn("coverage_assigned", kinds)
        self.assertIn("coverage_unavailable", kinds)
        self.assertEqual(kinds[-1], "idea_selected")

    def test_autonomous_followup_respects_budget_0_3_and_continuous(self):
        closed = {"path": "app.py", "integrated_sha": "abc1234567890"}
        # Budget 0 -> never chains
        self.db.set_prefs(autonomous_cycles=0)
        self.assertIsNone(engine.reserve_autonomous_followup(self.room, closed))

        # Budget 3 -> initial (1) + 2 followups -> stops on 3rd integration with summary
        self.db.set_prefs(autonomous_cycles=3)
        f1 = engine.reserve_autonomous_followup(self.room, {"path": "app.py", "integrated_sha": "sha111"})
        self.assertIsNotNone(f1)
        self.assertEqual(f1["cycle"], 2)
        f2 = engine.reserve_autonomous_followup(self.room, {"path": "app.py", "integrated_sha": "sha222"})
        self.assertIsNotNone(f2)
        self.assertEqual(f2["cycle"], 3)
        f3 = engine.reserve_autonomous_followup(self.room, {"path": "app.py", "integrated_sha": "sha333"})
        self.assertIsNone(f3)
        self.assertTrue(any((e.get("evidence") or {}).get("kind") == "auto_chain_completed" for e in self.room.events(10)))

        # Continuous (-1) keeps going across SHAs cleanly starting a new series
        self.db.set_prefs(autonomous_cycles=-1)
        f4 = engine.reserve_autonomous_followup(self.room, {"path": "app.py", "integrated_sha": "sha444"})
        self.assertIsNotNone(f4)
        self.assertEqual(f4["cycle"], 2)

    def test_hermes_payload_disables_exec_approval_and_paperclip_skips_noop_patch(self):
        pol = profile_policy("developer", "execute", ["app.py"])
        self.assertFalse(pol["interactive"])
        self.assertEqual(pol["exec_approval"], "never")

        hc = HermesClient(self.hermes_srv.url, self.hermes_srv.api_key)
        seen_payloads = []
        with patch.object(hc, "_request_json", side_effect=lambda m, p, payload=None, **kw: (seen_payloads.append((m, p, payload)) or {"state": "completed", "text": "ok"})):
            hc.start_run("run-1", "gpt-6.2-sol", [{"role": "user", "content": "hola"}], pol)
        run_calls = [pl for m, p, pl in seen_payloads if p == "/v1/runs"]
        self.assertEqual(len(run_calls), 1)
        self.assertFalse(run_calls[0]["interactive"])
        self.assertEqual(run_calls[0]["exec_approval"], "never")
        self.assertEqual(run_calls[0]["approval_mode"], "never")
        self.assertFalse(run_calls[0]["allow_exec"])
        self.assertTrue(run_calls[0]["disable_shell"])

        # PaperclipClient skips PATCH when existing agent already matches material fields
        import hashlib
        cid = "00000000-0000-4000-8000-000000000001"
        room_id = "room-noop"
        identity = hashlib.sha256(f"{room_id}\0profile:review".encode("utf-8")).hexdigest()
        existing = {
            "id": "ag-1",
            "name": "Brais",
            "role": "qa",
            "title": "Revisión",
            "capabilities": "Revisar",
            "adapterType": "hermes_gateway",
            "adapterConfig": {"model": "gpt-6.2-sol"},
            "metadata": {
                "source": "dotchat",
                "dotchat_room_id": room_id,
                "dotchat_identity": identity,
                "profile_id": "review",
                "role_kind": "verify",
                "dotchat_project_id": "proj-1",
                "dotchat_member_id": None,
                "dotchat_role_profile_id": "review",
                "dotchat_requested_provider": "openai",
                "dotchat_requested_model": "auto",
            },
        }
        pc = PaperclipClient("http://127.0.0.1:3100")
        calls = []
        def fake_req(method, path, body=None, **_):
            calls.append((method, path))
            if (method, path) == ("GET", f"/api/companies/{cid}/agents"):
                return {"items": [existing]}
            self.fail(f"Should not issue {method} {path}")
        with patch.object(pc, "_request_json", side_effect=fake_req):
            pc.sync_agent(cid, {
                "profile_id": "review",
                "room_id": room_id,
                "project_id": "proj-1",
                "name": "Brais",
                "role": "Revisión",
                "role_kind": "verify",
                "responsibility": "Revisar",
                "adapterType": "hermes_gateway",
                "adapterConfig": {"model": "gpt-6.2-sol", "apiKey": "secret-redacted"},
            })
        self.assertEqual(calls, [("GET", f"/api/companies/{cid}/agents")])


if __name__ == "__main__":
    unittest.main()
