import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from dotchat import dialogue_runner, hermes_receipts, paperclip_engine
from dotchat.hermes import HermesClient, HermesError


class HermesReceipts(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "Espacio #1"
        self.path = home / "services" / "studio-hermes" / "state.db"
        self.path.parent.mkdir(parents=True)
        self.room = SimpleNamespace(id="room-1", d={"common": "private/repo", "name": "Proyecto"},
                                    store=SimpleNamespace(home=home))
        self.run = {"run_id": "chat-1", "dispatch_id": "chat-1-f1", "started_at": 1000,
                    "worker_url": "http://127.0.0.1:8642", "agent": "A", "revision": "head"}
        self.messages = [{"role": "system", "content": "Revisa."},
                         {"role": "user", "content": '{"room":"Proyecto","message":"¿Qué cambiarías?"}'}]
        wire, self.run["hermes_receipt"] = hermes_receipts.prepare(self.room, self.run, self.messages)
        self.content = wire[-1]["content"]

    def cache(self):
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE sessions(id TEXT PRIMARY KEY, source, started_at, model, input_tokens,
                output_tokens, cache_read_tokens, actual_cost_usd, api_call_count, tool_call_count, message_count);
            CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id, role, content, timestamp,
                finish_reason, display_kind, tool_calls, active DEFAULT 1, compacted DEFAULT 0);
        """)

    def add_session(self, sid="api-first", *, content=None, reply="He revisado la prueba.", done=True):
        self.db.execute("INSERT INTO sessions VALUES (?, 'api_server', 1000.25, 'model', 100, 25, 5, NULL, 1, 0, ?)",
                        (sid, 3 if done else 1))
        self.db.execute("INSERT INTO messages(session_id, role, content, timestamp, display_kind) "
                        "VALUES (?, 'user', ?, 1000.30, 'internal_notification')",
                        (sid, self.content if content is None else content))
        if done:
            self.db.execute("INSERT INTO messages(session_id, role, content, timestamp, finish_reason) "
                            "VALUES (?, 'assistant', ?, 1042.1, 'stop')", (sid, reply))
            self.db.execute("INSERT INTO messages(session_id, role, timestamp) "
                            "VALUES (?, 'session_meta', 1042.2)", (sid,))
        self.db.commit()

    def recover(self):
        return hermes_receipts.recover(self.room, self.run)

    def interrupt(self, *, tracked=True):
        run = self.run
        run.update(provider="openai", max_tokens=3000, route_model="model", reasoning_effort="low",
                   dedup_key="one", reply=17)
        pc = self.room.d["paperclip"] = {"chat_run": run, "hermes_url": run["worker_url"]}
        if tracked:
            pc["pending_review"] = dict(review_id="review", current=run, state="running")
        self.room.save = Mock()
        client = self.client = Mock(spec=HermesClient)
        client.provider_label = "hermes"
        def disconnected(wire_id, model, messages, **kwargs):
            self.room.save.assert_called()
            self.content = messages[-1]["content"]
            self.assertIn(run["hermes_receipt"]["marker"], self.content)
            raise HermesError("interrupted", "sin conexión")
        client.chat_completion.side_effect = disconnected
        with patch.object(dialogue_runner.time, "time", return_value=1000):
            response = dialogue_runner._chat_completion(self.room, run, client, "chat-1-f1", self.messages)
        self.assertTrue(response["uncertain"])
        run.update(state="pending_recovery")
        # Reloading JSON drops object identity between current and chat_run.
        self.room.d["paperclip"] = json.loads(json.dumps(pc))
        return self.room.d["paperclip"]

    def poll(self, at):
        with patch.object(dialogue_runner.time, "time", return_value=at), patch.object(
                paperclip_engine, "make_clients", side_effect=AssertionError("unexpected network recovery")):
            return dialogue_runner.reconcile_chat_run(self.room)

    def test_disconnect_slow_answer_and_restart_reuse_exact_call_without_native_poll(self):
        pc = self.interrupt()
        self.cache()
        self.assertEqual(self.poll(1036)["status"], "running")
        self.add_session()
        self.assertEqual(self.poll(1043)["status"], "recovered")
        self.assertEqual(self.poll(1044)["status"], "idle")
        self.assertIsNone(pc["chat_run"])
        review = pc["pending_review"]
        self.assertEqual(review["state"], "ready")
        result = dialogue_runner._chat_completion(self.room, review["current"], self.client,
                                                   "chat-1-f1", self.messages)
        self.assertEqual(result["text"], "He revisado la prueba.")
        self.client.chat_completion.assert_called_once()

    def test_ordinary_late_reply_is_displayed_only_once_even_after_long_restart(self):
        pc = self.interrupt(tracked=False)
        self.cache()
        self.add_session()
        with patch.object(dialogue_runner, "_record_and_emit_chat_reply", return_value=(18, None, None)) as emit, \
                patch.object(paperclip_engine, "record_run_cost") as cost, \
                patch.object(paperclip_engine, "_repo_tracked_files", return_value=[]):
            self.assertEqual(self.poll(2500)["status"], "recovered")
            self.assertEqual(self.poll(2501)["status"], "idle")
        self.assertEqual(emit.call_args.kwargs["raw_text"], "He revisado la prueba.")
        self.assertEqual(pc["chat_ledger"]["one"]["replies"], [18])
        emit.assert_called_once()
        cost.assert_called_once()
        self.client.chat_completion.assert_called_once()

    def test_no_answer_closes_wait_and_allows_an_explicit_new_review(self):
        pc = self.interrupt()
        with patch.object(paperclip_engine, "orchestrator_announce", return_value=18) as announce:
            self.assertEqual(self.poll(1601)["status"], "uncertain")
            self.assertEqual(self.poll(1602)["status"], "idle")
        self.assertEqual(pc["pending_review"]["state"], "incomplete")
        self.assertNotIn("pendiente de verificación", announce.call_args.args[1])
        self.assertEqual(pc["chat_ledger"]["one"]["status"], "uncertain")
        self.client.chat_completion.assert_called_once()

    def test_cancelled_review_never_revives_or_publishes_late_reply(self):
        pc = self.interrupt()
        pc["pending_review"]["state"] = "cancelled"
        self.cache()
        self.add_session()
        self.assertEqual(self.poll(1050)["status"], "superseded")
        self.assertEqual(pc["pending_review"]["state"], "cancelled")
        self.assertIsNone(pc["chat_run"])
        self.client.chat_completion.assert_called_once()

    def test_changed_endpoint_does_not_restore_review(self):
        pc = self.interrupt()
        self.cache()
        self.add_session()
        pc["hermes_url"] = "http://127.0.0.1:8000"
        with patch.object(paperclip_engine, "orchestrator_announce", return_value=18):
            self.assertEqual(self.poll(1045)["status"], "uncertain")
        self.assertFalse(pc["pending_review"]["current"]["receipts"])

    def test_receipt_from_another_model_is_not_published(self):
        pc = self.interrupt()
        self.cache()
        self.add_session()
        self.db.execute("UPDATE sessions SET model='different-model'")
        self.db.commit()
        with patch.object(paperclip_engine, "orchestrator_announce", return_value=18):
            self.assertEqual(self.poll(1045)["status"], "uncertain")
        self.assertEqual(pc["pending_review"]["state"], "incomplete")
        self.assertFalse(pc["pending_review"]["current"]["receipts"])

    def test_late_nvidia_error_cannot_become_a_successful_reply(self):
        pc = self.interrupt()
        model = "nvidia/nemotron-3-ultra-550b-a55b"
        pc["chat_run"].update(provider="nvidia", route_model=model)
        reply = dict(state="completed", model=model, text="Provider said: HTTP 410 Gone")
        with patch.object(hermes_receipts, "recover", return_value=reply), \
                patch.object(paperclip_engine, "orchestrator_announce", return_value=18):
            self.assertEqual(self.poll(1045)["status"], "uncertain")
        self.assertFalse(pc["pending_review"]["current"]["receipts"])

    def test_terminal_native_timeout_unblocks_release_without_replaying(self):
        pc = self.interrupt()
        pc["chat_run"].pop("hermes_receipt")
        pc["chat_run"]["release_id"] = 17
        pc["pending_review"]["release_id"] = 17
        pc["auto_chain"] = dict(finishing=True, release=dict(event_id=17, state="final_polish"))
        with patch.object(paperclip_engine, "orchestrator_announce", return_value=18):
            self.assertEqual(self.poll(1601)["status"], "uncertain")
            self.assertEqual(self.poll(1602)["status"], "idle")
        self.assertEqual(pc["pending_review"]["state"], "incomplete")
        self.assertFalse(pc["auto_chain"]["finishing"])
        self.assertEqual(pc["auto_chain"]["release"]["state"], "incomplete")
        self.assertEqual(pc["chat_ledger"]["one"]["status"], "uncertain")
        self.client.chat_completion.assert_called_once()

    def test_cancel_during_local_read_wins_over_the_late_result(self):
        pc = self.interrupt()
        def cancel(room, run):
            pc["pending_review"]["state"] = "cancelled"
            return dict(text="late", state="completed")
        with patch.object(hermes_receipts, "recover", side_effect=cancel):
            self.assertEqual(self.poll(1050)["status"], "superseded")
        self.assertEqual(pc["pending_review"]["state"], "cancelled")
        self.assertFalse(pc["pending_review"]["current"]["receipts"])
        self.assertIsNone(pc["chat_run"])

    def test_prepare_is_private_non_mutating_and_unique_per_dispatch(self):
        receipt = self.run["hermes_receipt"]
        self.assertEqual(set(receipt), {"marker", "sha256"})
        self.assertNotIn("private", self.content)
        self.assertNotIn("cambiar", json.dumps(receipt))
        body = json.loads(self.content)
        self.assertEqual(body.pop("_dotchat_receipt"), receipt["marker"])
        self.assertEqual(body, json.loads(self.messages[-1]["content"]))
        _, other = hermes_receipts.prepare(self.room, self.run, self.messages)
        self.assertNotEqual(other["marker"], receipt["marker"])

    def test_final_reply_after_restart_against_exact_local_profile(self):
        self.cache()
        _, other = hermes_receipts.prepare(self.room, self.run, self.messages)
        self.add_session("api-other", content=self.content.replace(self.run["hermes_receipt"]["marker"],
                                                                    other["marker"]), reply="Otra sala")
        self.add_session()
        self.run = json.loads(json.dumps(self.run))
        before = self.path.read_bytes()
        reply = self.recover()
        self.assertEqual(reply, {"run_id": "chat-1-f1", "state": "completed", "finish_reason": "stop",
                                 "model": "model", "text": "He revisado la prueba.",
                                 "usage": {"input_tokens": 100, "output_tokens": 25, "cached_tokens": 5}})
        self.assertEqual(self.recover(), reply)
        self.assertEqual(self.path.read_bytes(), before)

    def test_unrelated_gateways_and_unsupported_messages_are_left_untouched(self):
        for url in ("http://127.0.0.1:9000", "http://localhost:8642.invalid", "https://gateway.internal", ""):
            with self.subTest(url=url):
                self.assertEqual(hermes_receipts.prepare(self.room, dict(self.run, worker_url=url), self.messages),
                                 (self.messages, None))
        for content in ("plain text", "[]", self.content):
            messages = [{"role": "user", "content": content}]
            self.assertEqual(hermes_receipts.prepare(self.room, self.run, messages), (messages, None))

    def test_no_creation_or_guessing_on_missing_schema_or_old_turns(self):
        self.assertIsNone(self.recover())
        self.assertFalse(self.path.exists())
        self.path.touch()
        self.assertIsNone(self.recover())
        self.cache()
        self.add_session()
        self.run.pop("hermes_receipt")
        self.assertIsNone(self.recover())

    def test_cannot_transfer_receipt_to_other_room_repo_agent_revision_or_attempt(self):
        self.cache()
        self.add_session()
        for key in ("run_id", "dispatch_id", "worker_url", "agent", "revision", "started_at"):
            with self.subTest(key=key):
                run = dict(self.run, **{key: 999 if key == "started_at" else "other"})
                self.assertIsNone(hermes_receipts.recover(self.room, run))
        self.room.id = "room-2"
        self.assertIsNone(self.recover())
        self.room.id = "room-1"
        self.room.d["common"] = "private/other"
        self.assertIsNone(self.recover())

    def test_even_an_unfinished_duplicate_is_ambiguous(self):
        self.cache()
        self.add_session()
        self.add_session("api-duplicate", done=False)
        self.assertIsNone(self.recover())

    def test_marker_quoted_in_later_conversation_is_not_a_second_dispatch(self):
        self.cache()
        self.add_session()
        self.add_session("api-next", content=json.dumps({"recent": [json.loads(self.content)]}))
        self.assertEqual(self.recover()["text"], "He revisado la prueba.")

    def test_changed_prompt_or_legacy_prompt_does_not_match(self):
        self.cache()
        self.add_session("api-old", content=self.messages[-1]["content"])
        self.add_session("api-changed", content=self.content.replace("Proyecto", "Proyecto2"))
        self.assertIsNone(self.recover())

    def test_partial_or_failed_turn_is_not_replayed(self):
        self.cache()
        self.add_session()
        for change in ("finish_reason='length'", "finish_reason=NULL", "display_kind='failed_turn'",
                       "active=0", "compacted=1", "tool_calls='tool'", "content=' '",
                       "timestamp=999.0", "timestamp=1601.0"):
            with self.subTest(change=change):
                self.db.execute(f"UPDATE messages SET {change} WHERE role='assistant'")
                self.db.commit()
                self.assertIsNone(self.recover())
                self.db.execute("DELETE FROM messages")
                self.db.execute("DELETE FROM sessions")
                self.add_session()
        self.db.execute("DELETE FROM messages WHERE role = 'session_meta'")
        self.db.commit()
        self.assertIsNone(self.recover())

    def test_only_one_isolated_chat_completion_in_dispatch_window(self):
        self.cache()
        self.add_session()
        for change in ("source='cli'", "api_call_count=2", "tool_call_count=1", "model=NULL",
                       "actual_cost_usd='bad'", "output_tokens=-1",
                       "started_at=999.9", "started_at=1001.1", "started_at=1601.2"):
            with self.subTest(change=change):
                self.db.execute(f"UPDATE sessions SET {change}")
                self.db.commit()
                self.assertIsNone(self.recover())
                self.db.execute("DELETE FROM messages")
                self.db.execute("DELETE FROM sessions")
                self.add_session()
