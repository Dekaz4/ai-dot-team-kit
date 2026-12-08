import unittest
from types import SimpleNamespace
from unittest.mock import patch

from dotchat import paperclip_engine
from dotchat.paperclip import PaperclipClient


COMPANY = "00000000-0000-4000-8000-000000000001"
PROJECTS = f"/api/companies/{COMPANY}/projects"
AGENTS = f"/api/companies/{COMPANY}/agents"


class PaperclipAgentSyncTests(unittest.TestCase):
    def test_company_coordinator_becomes_primary_without_changing_the_reviewers_role(self):
        client = PaperclipClient()
        reviewer = "00000000-0000-4000-8000-000000000002"
        coordinator = "00000000-0000-4000-8000-000000000003"
        other = "00000000-0000-4000-8000-000000000004"
        agents = {reviewer: {"id": reviewer, "name": "Brais", "role": "qa", "metadata": {"source": "dotchat", "profile_id": "review"}},
                  other: {"id": other, "name": "Otro", "role": "engineer"}}
        primary = {"primaryAgentId": reviewer}
        preference_path = f"/api/companies/{COMPANY}/primary-agent/me"

        def request(method, path, body=None, **_):
            if path == preference_path:
                if method == "PUT":
                    primary.update(body)
                return primary.copy()
            if path == AGENTS:
                if method == "GET":
                    return {"items": list(agents.values())}
                self.assertNotIn(coordinator, agents)
                agents[coordinator] = {**body, "id": coordinator, "status": "active"}
                return agents[coordinator]
            self.assertEqual((method, path, body), ("PATCH", f"/api/agents/{reviewer}", {"reportsTo": coordinator}))
            agents[reviewer].update(body)
            return agents[reviewer]

        with patch.object(client, "_request_json", side_effect=request) as calls:
            result = client.configure_dotchat_coordinator(company_id=COMPANY)
            self.assertEqual(result, {"id": coordinator, "name": "MASTER IA", "assigned": 1, "primary": True})
            self.assertEqual(agents[reviewer]["role"], "qa")
            self.assertNotIn("reportsTo", agents[other])
            self.assertEqual(primary["primaryAgentId"], coordinator)
            self.assertEqual(agents[coordinator]["role"], "ceo")
            self.assertFalse(agents[coordinator]["runtimeConfig"]["heartbeat"]["enabled"])
            self.assertTrue(agents[coordinator]["adapterConfig"]["readOnly"])
            calls.reset_mock()
            self.assertEqual(client.configure_dotchat_coordinator(company_id=COMPANY)["assigned"], 0)
            self.assertTrue(all(c.args[0] == "GET" for c in calls.call_args_list))

    def test_room_scope_and_updated_roster_fields(self):
        client = PaperclipClient()
        hermes = SimpleNamespace(base_url="http://127.0.0.1:8642", api_key="fixture-key")
        unrelated = {"id": "old-shared", "name": "Brais", "metadata": {"profile_id": "review"}}
        agents = {unrelated["id"]: unrelated.copy()}
        projects = [
            {"id": "same-name", "name": "Equipo", "primaryWorkspace": {"cwd": "C:/repos/project-old"}},
            {"id": "right-workspace", "name": "Equipo", "primaryWorkspace": {"cwd": "C:/repos/project"}},
        ]
        create_keys = []

        def request(method, path, body=None, *, idempotency_key=None):
            if (method, path) == ("GET", PROJECTS):
                return {"items": projects}
            if (method, path) == ("GET", AGENTS):
                return {"items": list(agents.values())}
            if (method, path) == ("POST", AGENTS):
                self.assertNotIn(idempotency_key, create_keys)
                create_keys.append(idempotency_key)
                agent_id = f"new-{len(create_keys)}"
                agents[agent_id] = {"id": agent_id, **body}
                return agents[agent_id]
            if method == "PATCH" and path.startswith("/api/agents/"):
                agent_id = path.rsplit("/", 1)[1]
                self.assertNotEqual(agent_id, unrelated["id"])
                agents[agent_id].update(body)
                return agents[agent_id]
            self.fail(f"Unexpected {method} {path}")

        store = SimpleNamespace(
            members={
                "brais": {"name": "Brais", "profile": "review", "provider": "openai",
                          "model": "gpt-5.2", "instructions": "Comprueba la regresión.", "version": 1},
                "sofia": {"name": "Sofia", "profile": "ux", "provider": "openai",
                          "model": "auto", "instructions": "Evalúa la navegación.", "version": 1},
            },
            rooms={},
        )

        def make_room(room_id):
            room = SimpleNamespace(
                id=room_id, root=r"C:\Repos\project", store=store,
                d={"name": "Equipo", "common": "repo", "members": ["brais", "sofia"],
                   "paperclip": {"company_id": COMPANY, "team_synced": True,
                                 "agent_map": {"review": {"agent_id": unrelated["id"]}}}},
                state=lambda: ({}, {"config": {"target": "main"}}),
                save=lambda: None, event=lambda *args, **kwargs: None,
            )
            store.rooms[room_id] = room
            return room

        profile = {"id": "review", "mid": "brais", "name": "Revisión técnica",
                   "responsibility": "Valida el alcance", "deliverable": "Dictamen independiente",
                   "skills": ["Pruebas"]}
        first = make_room("room-1")
        second = make_room("room-2")

        with patch.object(client, "_request_json", side_effect=request), patch.object(
            paperclip_engine.teams, "describe_team", return_value={"profiles": [profile]}
        ):
            self.assertTrue(paperclip_engine.team_sync_needed(first))
            result = paperclip_engine.sync_team(first, paperclip_client=client, hermes_client=hermes)
            self.assertFalse(paperclip_engine.team_sync_needed(first))
            paperclip_engine.sync_team(second, paperclip_client=client, hermes_client=hermes)
            self.assertEqual(result["project_id"], "right-workspace")
            first_agents = first.d["paperclip"]["agent_map"]
            second_agents = second.d["paperclip"]["agent_map"]
            reviewer_id = first_agents["review"]["agent_id"]
            self.assertNotEqual(reviewer_id, second_agents["review"]["agent_id"])
            self.assertEqual(len(create_keys), 4)

            reviewer = agents[reviewer_id]
            self.assertEqual(reviewer["metadata"]["dotchat_room_id"], first.id)
            self.assertEqual(reviewer["metadata"]["dotchat_project_id"], "right-workspace")
            self.assertEqual(reviewer["role"], "qa")
            self.assertEqual(reviewer["title"], "Revisión técnica")
            self.assertIn("Dictamen independiente", reviewer["capabilities"])
            self.assertIn("MASTER IA", reviewer["adapterConfig"]["instructions"])
            self.assertIn("Comprueba la regresión.", reviewer["adapterConfig"]["instructions"])
            self.assertEqual(reviewer["adapterConfig"]["payloadTemplate"]["model"], "gpt-5.2")
            self.assertNotIn("apiKey", first_agents["review"]["adapter"]["adapterConfig"])
            self.assertTrue(first_agents["member-sofia"]["policy"]["read_only"])

            store.members["brais"].update(name="BraisDos", instructions="", model="auto", version=2)
            self.assertTrue(paperclip_engine.team_sync_needed(first))
            paperclip_engine.sync_team(first, paperclip_client=client, hermes_client=hermes)
            self.assertEqual(first.d["paperclip"]["agent_map"]["review"]["agent_id"], reviewer_id)
            self.assertEqual(reviewer["name"], "BraisDos")
            self.assertNotIn("Comprueba la regresión.", reviewer["adapterConfig"]["instructions"])
            self.assertEqual(agents[second_agents["review"]["agent_id"]]["name"], "Brais")
            self.assertEqual(agents[unrelated["id"]], unrelated)
            self.assertEqual(len(create_keys), 4)
