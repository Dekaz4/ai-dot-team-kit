"""Free-form owner instructions, routed by the coordinator, with loopback-only workers."""
import json
import unittest

from dotchat import dialogue_runner, paperclip_engine as engine
from tests import test_studio_review_resume as fixture


class TeamActionTests(unittest.TestCase):
    events = fixture.StudioReviewResumeTests.events

    def setUp(self):
        fixture.StudioReviewResumeTests.setUp(self)
        self.store.set_prefs(auto_work=True, delegated=True)
        self.pc = self.room.d["paperclip"]
        self.order = "Quiero que el saludo quede bien incluso si escribo espacios antes del nombre."
        self.responses.extend([
            fixture.completion("@Brais, en app.py quitaría los espacios del nombre.", "propose"),
            fixture.completion("De acuerdo, en app.py probemos el saludo con espacios y sin ellos.", "agree"),
        ])

    def send(self, text, action="review", key="main", source="master", **options):
        message = (self.room.human(text, request_id=key) if source == "master" else
                   self.room.dekaz_message(text, request_id=key, dot_request=True))
        return engine.handle_chat_message(
            self.room, text=text, author="MASTER" if source == "master" else "Dekaz",
            origin_channel=source, message_id=message, request_id=key, team_action=action,
            allow_auto_execute=True, **options)

    def test_free_form_order_yields_one_verified_scope_and_preserves_original_request(self):
        self.assertFalse(dialogue_runner.is_discovery_request(self.order))
        self.assertFalse(engine._AUTONOMOUS_ACTION_RE.search(self.order))
        self.pc["auto_chain"] = {"paused": True, "release_stage": "done"}
        self.assertEqual(self.send(self.order, expected_revision=self.sha)["status"], "completed")
        self.assertTrue(self.send(self.order)["duplicate"])
        self.assertEqual(len(self.posts), 2)
        for post in self.posts:
            data = json.loads(post["messages"][-1]["content"])
            self.assertEqual(data["current_request"], self.order)
            self.assertEqual(data["repo_revision"], self.sha)
            self.assertEqual(data["team_action"], "review")
        self.assertEqual(len(self.events("auto_launch")), 1)
        task = self.pc["active_task"]
        self.assertEqual((task["path"], task["base_sha"]), ("app.py", self.sha))
        self.assertNotEqual(task["implementer"]["name"], task["reviewer"]["name"])

    def test_discussion_cannot_submit_or_replace_an_existing_proposal(self):
        previous = self.pc["last_proposal"] = {"path": "app.py", "title": "Trabajo previo"}
        self.send("¿Qué pensáis de recortar espacios en el saludo?", "discuss", source="dekaz")
        self.assertEqual(len(self.posts), 2)
        self.assertIn("Solo puedes conversar", self.posts[-1]["messages"][0]["content"])
        self.assertEqual(len(set(e["author"] for e in self.events("chat_reply"))), 2)
        self.assertIs(self.pc["last_proposal"], previous)
        self.assertIsNone(self.pc["active_task"])
        self.assertFalse(self.events("auto_launch"))

    def test_approval_pause_revision_and_delegation_are_not_inferred(self):
        self.room.d["blocked"] = True
        self.assertEqual(self.send(self.order, key="blocked")["status"], "busy")
        self.room.d["blocked"] = False
        self.pc["last_proposal"] = {"important": True}
        self.assertEqual(self.send(self.order, key="waiting")["status"], "busy")
        self.pc["last_proposal"] = None
        self.assertEqual(self.send(self.order, key="moved", expected_revision="0" * 40)["status"], "stale")
        self.assertFalse(self.posts)
        self.store.set_prefs(auto_work=True, delegated=False)
        self.send(self.order, source="dekaz")
        self.assertEqual(len(self.posts), 2)
        self.assertTrue(self.pc["last_proposal"])
        self.assertIsNone(self.pc["active_task"])

    def test_delegation_is_rechecked_after_agents_reply(self):
        def revoke():
            if self.events("chat_reply"):
                self.store.set_prefs(auto_work=False, delegated=False)

        self.send(self.order, on_progress=revoke)
        self.assertEqual(len(self.posts), 2)
        self.assertIsNone(self.pc["active_task"])

    def test_free_form_order_does_not_replace_an_incomplete_review(self):
        self.pc["pending_review"] = {"state": "incomplete", "review_id": "waiting", "text": "otro encargo"}
        self.assertEqual(self.send(self.order)["status"], "busy")
        self.assertEqual(self.pc["pending_review"]["text"], "otro encargo")
        self.assertFalse(self.posts)

    def test_reviewer_disagreement_prevents_execution(self):
        self.responses[-1] = fixture.completion("No estoy de acuerdo con el cambio de app.py.", "reject")
        self.send(self.order)
        self.assertFalse(self.events("auto_launch"))
        self.assertIsNone(self.pc["active_task"])

    def test_agreement_on_sensitive_work_only_prepares_an_owner_decision(self):
        self.send(self.order + " Conserva el token.")
        self.assertTrue(self.pc["last_proposal"]["important"])
        self.assertEqual(len(self.events("proposal_needs_master")), 1)
        self.assertIsNone(self.pc["active_task"])
