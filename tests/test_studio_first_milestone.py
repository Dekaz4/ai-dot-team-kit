"""First product and feasibility turns with disposable repositories and offline clients."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from dotchat import studio_handoff as handoff, studio_projects, teams
from dotchat.gitops import git
from dotchat.store import StoreDB


class FirstProductTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = StoreDB(Path(tmp.name) / "chat")
        self.addCleanup(self.store.close)
        self.store.set_prefs(auto_work=True, delegated=True, default_provider="nvidia")
        self.config = dict(enabled=True, use_hermes=True, has_key=True,
                           consent={"approved": True, "data_scope": {"code": True}})
        self.stub(handoff.opencode_settings, "public_settings", return_value=self.config)
        self.scope = self.stub(handoff.opencode_settings, "session_scope", return_value="consent")
        self.stub(handoff.opencode_executor, "_binary_command", return_value=["opencode"])
        self.paperclip = Mock(base_url="http://127.0.0.1:3031")
        self.paperclip.ensure_company.return_value = "company"
        self.paperclip.ensure_project.return_value = {"id": "project"}
        self.paperclip.sync_agent.side_effect = lambda company, spec: {"agent_id": "id-" + spec["profile_id"]}
        self.paperclip.find_issue_by_key.return_value = None
        self.paperclip.create_issue.return_value = {"id": "new-issue"}
        self.hermes = Mock(base_url="http://127.0.0.1:8642", provider_label="nvidia")
        self.hermes.resolve_model.side_effect = lambda model, **kwargs: model
        self.plan = dict(title="Estimar el margen de un encargo para autónomos",
                         criteria=["Se distingue el precio de los costes de materiales."],
                         paths=["app.py"], test=dict(kind="python_compile", input="Precio 20, coste 8",
                                                      expected="Margen estimado de 12"))
        self.contrast = dict(decision="ready", reason="Basta un cálculo local con datos ficticios.",
                             criterion="Al igualar coste y precio el margen es cero.")
        self.hermes.chat_completion.side_effect = self.answer

    def stub(self, obj, name, **kwargs):
        mock = patch.object(obj, name, **kwargs)
        self.addCleanup(mock.stop)
        return mock.start()

    def answer(self, run_id, model, messages, **kwargs):
        content = json.loads(messages[-1]["content"])
        evidence = json.loads(content["evidence"])
        self.assertEqual(evidence["objective"], self.room.d["studio_project"]["objective"])
        self.assertEqual(kwargs["toolsets"], [])
        if "plan" in evidence:
            self.assertEqual(evidence["plan"], self.plan)
            reply = self.contrast
        else:
            reply = self.plan
        return dict(text=json.dumps(reply), state="completed", model=model)

    def create(self, objective="Aplicación para ganar dinero"):
        self.room = studio_projects.create_project(self.store, objective, request_id="first")
        self.pc = self.room.d["paperclip"]
        self.initial = self.room.d["studio_project"]["sha"]

    def start(self, key="a"):
        return handoff.start(self.room, message_id=3, request_id=key, paperclip_client=self.paperclip,
                             hermes_client=self.hermes)

    def visible_advice(self):
        return [e for e in self.room.events() if not e.get("internal_coordination") and e.get("specialist")]

    def integrate_docs(self):
        self.create()
        (Path(self.room.root) / "README.md").write_text("Alcance del proyecto", encoding="utf-8")
        git(self.room.root, "-c", "user.name=Studio", "-c", "user.email=studio@example.invalid",
            "commit", "-am", "Aclarar el objetivo")
        tip = git(self.room.root, "rev-parse", "HEAD")
        closed = dict(state="closed", path="README.md", base_sha=self.initial, target="main",
                      head_sha=tip, approved_sha=tip, integrated_sha=tip,
                      approvals=[dict(reviewer_id="id-review", decision="approve", sha=tip)],
                      deliveries=[dict(sha=tip, tests=dict(ok=True, summary="utf8:README.md"))],
                      implementer={"agent_id": "id-software"}, reviewer={"agent_id": "id-review"})
        self.pc["history"] = [closed]
        self.pc["studio_launch"] = dict(sha=self.initial, state="blocked", seen=0)
        return closed

    def test_followup_after_reviewed_docs_starts_one_product_on_exact_tip(self):
        from dotchat import studio_launch
        closed = self.integrate_docs()
        manifest = studio_projects._current_manifest(self.room, self.room.d["studio_project"])
        self.assertEqual((manifest["status"], manifest["sha"]), ("scaffold", closed["integrated_sha"]))
        self.assertFalse(manifest["tests"]["ok"])
        follow = handoff.engine.reserve_autonomous_followup(self.room, closed)
        self.assertTrue(follow["first_product"])
        self.assertIsNone(handoff.engine.reserve_autonomous_followup(self.room, closed))
        self.assertEqual(studio_launch.projection(self.room)["action"], "retry")
        ticket = studio_launch.request(self.room, follow["event_id"])
        self.assertTrue(ticket)
        with patch.object(handoff.engine, "make_clients", return_value=(self.paperclip, self.hermes)):
            result = studio_launch.run(self.room, ticket)
            self.assertIsNone(studio_launch.run(self.room, ticket))
        self.assertEqual((result or {}).get("action"), "submitted", self.room.events()[-1]["text"])
        self.paperclip.create_issue.assert_called_once()
        task = self.pc["active_task"]
        self.assertEqual(task["base_sha"], closed["integrated_sha"])
        self.assertEqual(self.room.d["studio_project"]["sha"], self.initial)
        self.assertEqual(task["allowed_paths"], ["app.py"])
        self.assertNotEqual(task["implementer"]["agent_id"], task["reviewer"]["agent_id"])
        self.assertFalse(studio_launch.projection(self.room))

    def test_unverified_documentation_or_dirty_tree_never_moves_the_base(self):
        closed = self.integrate_docs()
        for field, value in (("approved_sha", self.initial), ("reviewer", closed["implementer"]),
                             ("state", "rejected"), ("base_sha", "other"), ("approvals", []), ("deliveries", [])):
            with patch.dict(closed, {field: value}):
                self.assertFalse(handoff.can_start(self.room))
        with patch.dict(self.pc, {"auto_chain": {"paused": True}}):
            self.assertFalse(handoff.can_start(self.room))
        with patch.dict(self.pc, {"pending_approvals": ["waiting"]}):
            self.assertFalse(handoff.can_start(self.room))
        (Path(self.room.root) / "app.py").write_text("local edit", encoding="utf-8")
        self.assertEqual(self.start()["action"], "handoff_pending")
        self.assertFalse(self.hermes.mock_calls or self.paperclip.mock_calls)

    def test_delegated_search_queues_product_while_manual_review_stays_read_only(self):
        from dotchat.webapp import ChatBackend
        self.create()
        from threading import RLock
        backend = Mock(lock=RLock(), _queued_review_sources={})
        options = dict(text="Revisad qué aportaría más valor", author="MASTER", origin_channel="master",
                       message_id=3, request_id=None, team_discussion=True, project_search=True)
        ChatBackend._drive_paperclip_chat_async(backend, self.room, **options, allow_auto_execute=False)
        backend._queue_milestone.assert_not_called()
        ChatBackend._drive_paperclip_chat_async(backend, self.room, **options, allow_auto_execute=True)
        backend._queue_milestone.assert_called_once()
        self.assertTrue(backend._queue_milestone.call_args.args[1])
        self.assertEqual(self.pc["studio_launch"]["state"], "queued")

    def test_timeout_after_creation_reuses_issue_key_without_repeating_the_debate(self):
        self.create()
        self.paperclip.create_issue.side_effect = TimeoutError("Lost after creation")
        self.assertEqual(self.start()["action"], "handoff_pending")
        key = self.paperclip.create_issue.call_args.kwargs["idempotency_key"]
        self.paperclip.find_issue_by_key.return_value = {"id": "existing-issue"}
        self.assertEqual(self.start("manual-retry")["action"], "submitted")
        self.assertEqual(self.paperclip.find_issue_by_key.call_args.args[1], key)
        self.assertEqual(self.pc["active_task"]["issue_id"], "existing-issue")
        self.assertNotIn("studio_submission", self.pc)
        self.paperclip.create_issue.assert_called_once()
        self.assertEqual(self.hermes.chat_completion.call_count, 2)

    def test_cancel_before_first_delivery_offers_a_new_order_without_replaying(self):
        from dotchat import studio_launch
        self.create()
        self.assertEqual(self.start()["action"], "submitted")
        self.pc["studio_launch"] = dict(state="submitted", seen=3, message_id=3)
        handoff.engine.cancel_task(self.room, paperclip_client=self.paperclip, hermes_client=self.hermes)
        self.assertEqual(studio_launch.projection(self.room)["action"], "start")
        self.assertIsNone(studio_launch.request(self.room, 3))
        self.assertTrue(studio_launch.request(self.room, 4))
        self.assertTrue(self.start()["duplicate"])
        self.paperclip.create_issue.assert_called_once()

    def test_cancelled_uncertain_submission_must_be_accounted_for_before_a_new_task(self):
        from dotchat import studio_commands
        self.create()
        self.pc["studio_launch"] = dict(state="blocked", message_id=3, seen=3, epoch=0)
        self.paperclip.create_issue.side_effect = TimeoutError("Lost after creation")
        self.assertEqual(self.start()["action"], "handoff_pending")
        studio_commands.control(self.room, "cancel")
        self.pc["auto_chain"]["paused"] = False
        self.paperclip.find_issue_by_key.return_value = {"id": "old-issue", "status": "in_progress"}
        self.assertEqual(self.start("again")["action"], "handoff_pending")
        self.paperclip.create_issue.assert_called_once()
        self.paperclip.find_issue_by_key.side_effect = [{"id": "old-issue", "status": "cancelled"}, None]
        self.paperclip.create_issue.side_effect = None
        self.assertEqual(self.start("new")["action"], "submitted")
        self.assertEqual(self.paperclip.create_issue.call_count, 2)
        self.assertNotIn("studio_cancelled_submission", self.pc)

    def test_free_form_instruction_from_chat_to_decision_two_specialists_and_one_issue(self):
        from dotchat import studio_launch
        self.create()
        instruction = "Quiero que un autónomo vea el margen de un trabajo después de descontar el material."
        mid = self.room.human(instruction, request_id="natural")

        def respond(run_id, model, messages, **kwargs):
            payload = json.loads(messages[-1]["content"])
            evidence = json.loads(payload["evidence"])
            if "allowed" in evidence:
                self.assertIn("build", evidence["allowed"])
                self.assertEqual(evidence["instruction"], instruction)
                reply = {"action": "build"}
            else:
                self.assertIn(instruction, evidence["objective"])
                reply = self.contrast if "plan" in evidence else self.plan
            return dict(text=json.dumps(reply), state="completed", model=model)

        self.hermes.chat_completion.side_effect = respond
        with patch.object(handoff.engine, "make_clients", return_value=(self.paperclip, self.hermes)):
            ticket = studio_launch.request(self.room, mid, interpret=True)
            result = studio_launch.run(self.room, ticket)
        self.assertEqual((result or {}).get("action"), "submitted", self.room.events()[-1]["text"])
        self.assertEqual(self.hermes.chat_completion.call_count, 3)
        self.paperclip.create_issue.assert_called_once()
        self.assertEqual(self.pc["active_task"]["base_sha"], self.initial)

    def test_scaffold_two_real_turns_one_task_and_a_different_code_reviewer(self):
        self.create()
        self.assertEqual(set(self.room.state()[1]["config"]["profiles"]), {"software", "review"})
        self.config["consent"]["approved"] = False
        self.assertEqual(self.start("no-grant")["action"], "handoff_pending")
        self.assertFalse(self.hermes.mock_calls or self.paperclip.mock_calls)
        self.config["consent"]["approved"] = True
        result = self.start()
        self.assertEqual(result["action"], "submitted", result)
        self.assertTrue(self.start()["duplicate"])
        self.assertEqual(self.hermes.chat_completion.call_count, 2)
        self.paperclip.create_issue.assert_called_once()
        task = self.pc["active_task"]
        self.assertEqual(task["implementer"]["profile_id"], "software")
        self.assertEqual(task["reviewer"]["profile_id"], "review")
        self.assertNotEqual(task["implementer"]["agent_id"], task["reviewer"]["agent_id"])
        self.assertEqual(task["allowed_paths"], ["app.py"])
        self.assertIn(self.contrast["criterion"], task["criteria"])
        self.assertIn("Margen estimado de 12", task["criteria"][-1])
        first, second = self.visible_advice()
        self.assertNotEqual(first["author"], second["author"])
        self.assertEqual(second["author"], task["implementer"]["name"])
        self.assertIn("@" + second["author"], first["text"])
        self.assertEqual(second["reply"], first["id"])
        self.assertIn(self.contrast["reason"], second["text"])
        self.assertNotIn('"criteria"', first["text"])
        self.assertEqual([e["evidence"]["run_id"] for e in [first, second]],
                         [call.args[0] for call in self.hermes.chat_completion.call_args_list])
        self.assertEqual(git(self.room.root, "rev-parse", "HEAD"), self.initial)
        self.assertEqual(git(self.room.root, "status", "--porcelain"), "")

    def test_revise_is_visible_and_incomplete_assessments_cannot_open_an_issue(self):
        self.create("Aplicación de inventario")
        self.contrast = {"decision": "revise", "reason": "Falta precisar qué dato identifica cada producto."}
        self.assertEqual(self.start()["action"], "handoff_pending")
        self.assertIn(self.contrast["reason"], self.visible_advice()[-1]["text"])
        self.contrast = {"decision": "ready", "reason": "Todo correcto"}
        self.assertEqual(self.start("retry")["action"], "handoff_pending")
        self.assertEqual(len(self.visible_advice()), 3)
        self.paperclip.create_issue.assert_not_called()

    def test_existing_readme_only_room_gets_web_owner_and_keeps_reviewer(self):
        # Simulate the former adoption path without an explicit Studio kind.
        adopt = self.store.register_or_adopt
        with patch.object(self.store, "register_or_adopt",
                          side_effect=lambda *args, **kw: adopt(*args, **{**kw, "studio_kind": ""})):
            self.create("Panel HTML de pedidos")
        original = {self.store.members[mid]["profile"]: mid for mid in self.room.d["members"]}
        self.assertEqual(set(original), {"docs", "review"})
        self.plan.update(title="Filtrar una lista de pedidos de ejemplo", paths=["index.html", "app.js"],
                         criteria=["Se muestra el pedido indicado."],
                         test=dict(kind="html_markup", input="Pedido 8", expected="Se muestra el pedido 8"))
        self.contrast.update(reason="El filtro funciona con datos locales.",
                             criterion="Al buscar una referencia desconocida se muestra la lista vacía.")
        outcome = self.start()
        self.assertEqual(outcome["action"], "submitted", outcome)
        task = self.pc["active_task"]
        self.assertEqual(task["implementer"]["profile_id"], "frontend")
        self.assertEqual(self.pc["agent_map"]["review"]["member_id"], original["review"])
        self.assertEqual(task["allowed_paths"], ["index.html", "app.js"])
        self.assertEqual(set(self.pc["agent_map"]), {"frontend", "review"})

    def test_pause_between_turns_and_revocation_during_second_turn(self):
        self.create()
        def late(*args, **kwargs):
            response = self.answer(*args, **kwargs)
            if self.hermes.chat_completion.call_count == 1:
                self.pc["control_epoch"] = 1
            elif self.hermes.chat_completion.call_count == 3:
                self.scope.return_value = "revoked"
            return response
        self.hermes.chat_completion.side_effect = late
        self.assertEqual(self.start()["action"], "handoff_cancelled")
        self.assertFalse(self.visible_advice())
        self.assertEqual(self.start("retry")["action"], "handoff_cancelled")
        self.assertEqual(self.hermes.chat_completion.call_count, 3)
        self.assertEqual(len(self.visible_advice()), 1)
        self.paperclip.create_issue.assert_not_called()

    def test_no_guarantees_and_no_technical_claims_from_untrusted_data(self):
        with self.assertRaises(ValueError):
            handoff._plan(None, json.dumps({**self.plan, "title": "Ingresos garantizados"}), ("app.py",),
                          "python_compile")
        with self.assertRaises(ValueError):
            handoff._contrast(json.dumps({**self.contrast, "command": "run"}))

    def test_technology_selection_only_changes_studio_starters(self):
        with patch.object(teams, "_scan", return_value=({"docs": ("README.md", 1)}, [], (1, 1))):
            snap = dict(commit="a" * 40, tools=[], tracked=1)
            for objective, skill in (("Aplicación para ganar dinero", "software"), ("Panel HTML", "frontend"),
                                     ("Juego sencillo de memoria", "game"), ("Aplicación Android", "android")):
                args = (".", "Mi proyecto", snap, "main", objective)
                self.assertEqual(teams.build_brief(*args, studio_kind="scaffold")["needs"], [skill])
                self.assertIn("docs", teams.build_brief(*args)["needs"])
