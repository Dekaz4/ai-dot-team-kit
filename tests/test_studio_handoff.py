"""First handoff to mocked services. No execution of project code."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from dotchat import studio_handoff as handoff


class FirstMilestoneTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pc = {}
        self.project = dict(kind="scaffold", sha="a"*40, path=tmp.name, objective="App para organizar pedidos")
        self.room = SimpleNamespace(
            id="new", root=tmp.name, d=dict(common=tmp.name, paperclip=self.pc, studio_project=self.project),
            store=SimpleNamespace(get_prefs=lambda: dict(auto_work=True, delegated=True)),
            save=Mock(), event=Mock(), engine=lambda: "paperclip")
        self.room.store.rooms = {"new": self.room}
        self.config = dict(enabled=True, use_hermes=True, has_key=True, binary_path="",
                           consent={"approved": True, "data_scope": {"code": True}})
        self.plan = dict(title="Crear y consultar un pedido", criteria=["El usuario recupera el pedido."],
                         paths=["app.py", "storage.py"],
                         test=dict(kind="python_compile", input="Pedido 8", expected="Se muestra el pedido 8"))
        self.mock(handoff.opencode_settings, "public_settings", return_value=self.config)
        self.scope = self.mock(handoff.opencode_settings, "session_scope", return_value="consent")
        self.mock(handoff.opencode_executor, "_binary_command", return_value=["opencode"])
        self.mock(handoff, "git", side_effect=lambda path, command, *args:
                  {"symbolic-ref": "refs/heads/main", "rev-parse": self.project["sha"], "status": ""}[command])
        self.advice = self.mock(handoff.engine, "consult_specialist",
                                return_value={"result": json.dumps(self.plan), "run_id": "analysis"})
        self.submit = self.mock(handoff.engine, "submit_request",
                                return_value=dict(queued=False, task={"issue_id": "pc1"}))

    def mock(self, module, name, **kwargs):
        item = patch.object(module, name, **kwargs)
        self.addCleanup(item.stop)
        return item.start()

    def start(self, key="a"):
        return handoff.start(self.room, message_id=3, request_id=key, origin_channel="dekaz")

    def test_strict_filter_scope_and_one_issue_on_replay(self):
        for text in ["Sigue", "Implementa el primer hito", "@equipo, sigue."]:
            self.assertTrue(handoff.eligible(self.room, text))
        for text in ["Continúa el encargo de ventas", "Sigue en #app.py", "Sigue con la revisión", "¿Y ahora?"]:
            self.assertFalse(handoff.eligible(self.room, text))
        first = self.start()
        self.assertEqual(first["action"], "submitted")
        self.assertTrue(self.start()["duplicate"])
        self.advice.assert_called_once()
        self.assertFalse(self.advice.call_args.kwargs["visible"])
        self.assertEqual(self.advice.call_args.kwargs["existing"], {"name": handoff.engine.ORCHESTRATOR_NAME})
        self.submit.assert_called_once()
        args = self.submit.call_args.kwargs
        self.assertEqual(args["path"], "app.py")
        self.assertEqual(args["extra_paths"], ["storage.py"])
        self.assertTrue(args["create_path"])
        self.assertEqual(args["expected_base"], self.project["sha"])
        self.assertIn("pedido 8", args["criteria"][-1])
        self.assertEqual(self.pc["studio_handoff"]["state"], "submitted")
        self.assertEqual(self.pc["studio_handoff"]["run_id"], "analysis")
        self.assertEqual(list(Path(self.room.root).iterdir()), [])

    def test_no_work_during_review_closing_or_after_delivery(self):
        for state in [dict(pending_review={"state": "ready"}), dict(active_task={"state": "running"}),
                      dict(history=[{"integrated_sha": "b"*40}]), dict(auto_chain={"release": {"state": "done"}}),
                      dict(auto_chain={"finishing": True}), dict(chat_run={"id": "x"})]:
            self.pc.update(state)
            self.assertFalse(handoff.eligible(self.room, "Sigue"))
            self.pc.clear()
        self.project["kind"] = "invoice"
        self.assertFalse(handoff.eligible(self.room, "Sigue"))

    def test_invalid_new_files_and_malformed_plans_never_become_tasks(self):
        (Path(self.room.root) / "MODEL.PY").write_text("reserved", encoding="utf-8")
        for i, paths in enumerate([[], ["app.py", "../other.py"], ["app.py", "model.py"], ["app.py", "app.py"],
                                   ["app.py", ".git/config"], ["app.py", "setup.py"], ["app.py", "requirements.txt"],
                                   ["app.py", "a", "b", "c", "d", "e"], ["index.html"], ["app.py", "sub/file.py"]]):
            self.advice.return_value = {"result": json.dumps({**self.plan, "paths": paths})}
            self.assertEqual(self.start(str(i))["action"], "handoff_pending")
        for i, raw in enumerate(["{", "{}", json.dumps({**self.plan, "test": "python app.py"}),
                                 json.dumps({**self.plan, "command": "anything"})]):
            self.advice.return_value = {"result": raw}
            self.assertEqual(self.start("bad-" + str(i))["action"], "handoff_pending")
        self.submit.assert_not_called()

    def test_no_charge_for_missing_scope_delegation_or_unsupported_sdk(self):
        self.config["consent"]["data_scope"]["code"] = False
        self.assertEqual(self.start()["action"], "handoff_pending")
        self.config["consent"]["data_scope"]["code"] = True
        self.config["use_hermes"] = False
        self.start("b")
        self.config["use_hermes"] = True
        self.room.store.get_prefs = lambda: dict(delegated=False)
        self.start("c")
        self.room.store.get_prefs = lambda: dict(delegated=True, auto_work=True)
        self.project["objective"] = "Aplicación Android para pedidos"
        self.assertIn("SDK", self.start("d")["text"])
        self.advice.assert_not_called()
        self.submit.assert_not_called()

    def test_pause_resume_and_consent_change_drop_late_analysis(self):
        def late(*args, **kwargs):
            self.pc["control_epoch"] = 1
            return {"result": json.dumps(self.plan)}
        self.advice.side_effect = late
        self.assertEqual(self.start()["action"], "handoff_cancelled")
        self.advice.side_effect = None
        self.scope.side_effect = ["t1", "t2"]
        self.assertEqual(self.start("second")["action"], "handoff_cancelled")
        self.submit.assert_not_called()

    def test_provider_failure_has_no_automatic_retry(self):
        self.advice.side_effect = RuntimeError("private diagnostic")
        result = self.start()
        self.assertEqual(result["action"], "handoff_pending")
        self.assertNotIn("private diagnostic", result["text"])
        self.start()
        self.advice.assert_called_once()
        self.submit.assert_not_called()

    def test_stop_during_paperclip_confirmation_pauses_new_turn(self):
        def late(*args, **kwargs):
            self.pc["control_epoch"] = 1
            self.pc["active_task"] = {"issue_id": "pc1", "state": "ready"}
            return {"task": self.pc["active_task"]}
        self.submit.side_effect = late
        pause = self.mock(handoff.engine, "pause_task")
        self.assertEqual(self.start()["action"], "handoff_cancelled")
        pause.assert_called_once()
