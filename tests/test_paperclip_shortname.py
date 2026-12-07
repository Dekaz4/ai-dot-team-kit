import hashlib
import unittest
from unittest.mock import patch

from dotchat.paperclip import PaperclipClient, PaperclipError


class AgentShortnameTests(unittest.TestCase):
    company = "adc6f0c8-dcfa-46a0-926b-111111111111"
    room = "test-room"
    member = "test-member"

    def setUp(self):
        self.client = PaperclipClient()
        self.spec = dict(profile_id="chat-local", room_id=self.room, member_id=self.member, name="Vega")
        self.identity = hashlib.sha256(f"{self.room}\0member:{self.member}".encode()).hexdigest()
        self.foreign = dict(id="foreign-agent", name="Vega", urlKey="vega")
        self.own = dict(id="room-agent", name="Vega 2", urlKey="vega-2", metadata=dict(
            source="dotchat", dotchat_room_id=self.room, dotchat_identity=self.identity
        ))
        self.conflict = PaperclipError("conflict", "Agent shortname 'vega' is already in use in this company", status=409)

    def test_existing_agent_preserves_native_alias_and_identity_on_collision(self):
        with patch.object(self.client, "_request_json", side_effect=[
            {"items": [self.foreign, self.own]}, self.conflict, self.own,
        ]) as wire:
            result = self.client.sync_agent(self.company, self.spec)
        self.assertEqual(result["agent_id"], "room-agent")
        attempt, fallback = [call.args for call in wire.call_args_list[1:]]
        self.assertEqual(attempt[:2], ("PATCH", "/api/agents/room-agent"))
        self.assertEqual(fallback[:2], attempt[:2])
        self.assertEqual(attempt[2]["name"], "Vega")
        self.assertNotIn("name", fallback[2])
        self.assertEqual(fallback[2]["metadata"]["dotchat_identity"], self.identity)

    def test_new_agent_uses_scoped_alias_and_resync_keeps_same_record(self):
        alias = f"Vega {self.identity[:12]}"
        created = {**self.own, "name": alias}
        with patch.object(self.client, "_request_json", side_effect=[
            {"items": [self.foreign]}, self.conflict, created,
            {"items": [self.foreign, created]}, self.conflict, created,
        ]) as wire:
            first = self.client.sync_agent(self.company, self.spec)
            second = self.client.sync_agent(self.company, self.spec)
        self.assertEqual(first["agent_id"], second["agent_id"])
        self.assertEqual(wire.call_args_list[2].args[2]["name"], alias)
        self.assertEqual([call.args[0] for call in wire.call_args_list], [
            "GET", "POST", "POST", "GET", "PATCH", "PATCH"
        ])

    def test_other_conflicts_are_not_retried(self):
        with patch.object(self.client, "_request_json", side_effect=[
            {"items": [self.foreign, self.own]}, PaperclipError("conflict", "different conflict", status=409),
        ]) as wire:
            with self.assertRaises(PaperclipError):
                self.client.sync_agent(self.company, self.spec)
        self.assertEqual(wire.call_count, 2)
