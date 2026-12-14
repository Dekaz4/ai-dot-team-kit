import unittest
import io
import json
from urllib.error import HTTPError, URLError
from types import SimpleNamespace
from unittest.mock import patch

from dotchat import paperclip_engine
from dotchat.paperclip import PaperclipClient
from dotchat.hermes import HermesError, NvidiaHermesClient, OpenRouterFreeClient
from dotchat.nvidia import NVIDIA_BASE_URL, NVIDIA_DEFAULT_MODEL, NvidiaNemotronClient


COMPANY = "00000000-0000-4000-8000-000000000001"
PROJECTS = f"/api/companies/{COMPANY}/projects"
AGENTS = f"/api/companies/{COMPANY}/agents"


class PaperclipAgentSyncTests(unittest.TestCase):
    def test_nvidia_run_keeps_its_transport_when_studio_is_switched(self):
        lookups = []

        def credentials(provider, alias):
            lookups.append((provider, alias))
            return ({"nvidia": "fixture-nvidia", "paperclip": "fixture-pc"}[provider], "", "fixture")

        room = SimpleNamespace(
            id="room", d={"paperclip": {"llm_provider": "nvidia", "chat_run": {"run_id": "chat"}}},
            save=lambda: None, store=SimpleNamespace(get_api_key=credentials),
        )
        paperclip_engine.set_room_provider(room, "openai", requested_model="auto")
        self.assertEqual(paperclip_engine.room_llm_provider(room), "nvidia")
        coordinator, worker = paperclip_engine.make_clients(room)
        self.assertIsInstance(worker, NvidiaNemotronClient)
        self.assertEqual(worker.base_url, NVIDIA_BASE_URL)
        self.assertTrue(coordinator.record_only)
        self.assertEqual(lookups, [("paperclip", "DEFAULT"), ("nvidia", "DEFAULT")])
        room.d["paperclip"]["chat_run"] = None
        self.assertEqual(paperclip_engine.room_llm_provider(room), "openai")

    def test_nvidia_gateway_run_is_pinned_without_sending_the_nvidia_key_to_hermes(self):
        lookups = []
        prefs = {"nvidia_transport": "hermes"}
        gateway_url = "http://127.0.0.1:8642"

        def credentials(provider, alias):
            lookups.append(provider)
            return ({"hermes": "fixture-local", "paperclip": "fixture-pc"}[provider], "", "fixture")

        pc = {"llm_provider": "nvidia", "hermes_url": gateway_url}
        room = SimpleNamespace(d={"paperclip": pc}, store=SimpleNamespace(get_api_key=credentials, get_prefs=lambda: prefs))
        coordinator, worker = paperclip_engine.make_clients(room)
        self.assertIsInstance(worker, NvidiaHermesClient)
        self.assertEqual(worker.api_key, "fixture-local")
        self.assertTrue(coordinator.record_only)
        pc["active_task"] = {"active_run": {"run_id": "issue", "provider": "nvidia", "worker_url": gateway_url,
                                           "nvidia_transport": "hermes"}}
        prefs["nvidia_transport"] = "direct"
        _, pinned = paperclip_engine.make_clients(room)
        self.assertIsInstance(pinned, NvidiaHermesClient)
        self.assertEqual(pinned.base_url, gateway_url)
        pc["hermes_url"] = "http://127.0.0.1:8643"
        with self.assertRaises(HermesError) as changed:
            paperclip_engine.make_clients(room)
        self.assertEqual(changed.exception.kind, "endpoint_changed")
        self.assertNotIn("nvidia", lookups)

    def test_free_connection_checks_catalog_and_key_independently_without_inference(self):
        client = OpenRouterFreeClient("fixture", "http://127.0.0.1:13182")
        key_status, catalog_online, calls = 401, True, []

        def response(req, **_):
            calls.append((req.get_method(), req.full_url, req.get_header("Authorization")))
            if req.full_url.endswith("/key"):
                if key_status != 200:
                    raise HTTPError(req.full_url, key_status, "rejected", {}, None)
                data = {"data": {"label": "fixture"}}
            else:
                self.assertTrue(req.full_url.endswith("/models"))
                if not catalog_online:
                    raise URLError("offline")
                data = {"data": [{"id": "test/model:free"}, {"id": "test/paid"}]}
            return io.BytesIO(json.dumps(data).encode())

        with patch("dotchat.hermes._opener") as opener:
            opener.return_value.open.side_effect = response
            denied = client.connection_status()
            self.assertTrue(denied["configured"] and denied["catalog_accessible"])
            self.assertFalse(denied["ok"] or denied["credential_verified"])
            self.assertEqual(denied["models"], ["test/model:free"])
            key_status, catalog_online = 200, False
            offline = client.connection_status()
            self.assertTrue(offline["credential_verified"])
            self.assertFalse(offline["ok"] or offline["catalog_accessible"])
            catalog_online = True
            self.assertFalse(client.connection_status(required_model="retired:free")["ok"])
            self.assertTrue(client.verify(required_model="test/model:free")["ok"])
        self.assertTrue(all(method == "GET" for method, _, _ in calls))
        self.assertTrue(all(not auth if url.endswith("/models") else auth == "Bearer fixture" for _, url, auth in calls))

    def test_record_only_native_issue_cannot_wake_a_model(self):
        client = PaperclipClient(record_only=True)
        issue = {"id": "issue"}
        assigned = {**issue, "assigneeAgentId": COMPANY, "assigneeUserId": None}
        with patch.object(client, "_request_json", side_effect=[issue, assigned, {**assigned, "status": "in_progress"}]) as requests:
            client.create_issue(COMPANY, title="Prueba", criteria=["OK"], path="x", base_sha="a",
                                assignee_id=COMPANY, idempotency_key="test", company_id=COMPANY)
            client.claim_issue("issue", COMPANY, "run", "execute")
            client.start_run("issue", agent_id=COMPANY, run_id="run", phase="execute", idempotency_key="turn")
        self.assertEqual(len(requests.call_args_list), 3)
        self.assertNotIn("assigneeAgentId", requests.call_args_list[0].args[2])
        self.assertEqual(requests.call_args_list[1].args[2], {
            "assigneeAgentId": COMPANY, "assigneeUserId": None, "deferWakeForGoal": True,
        })
        self.assertEqual(requests.call_args_list[2].args[2], {"state": "running", "status": "in_progress"})
        self.assertFalse(any(call.args[1].endswith(("/claim", "/runs")) for call in requests.call_args_list))

    def test_recovery_refuses_new_host_without_sending_the_previous_credential(self):
        stored = {"provider": "openrouter", "worker_url": "http://127.0.0.1:8001", "paperclip_url": "http://127.0.0.1:3100"}
        room = SimpleNamespace(d={"paperclip": {"active_task": {"active_run": stored}}}, store=SimpleNamespace(
            get_api_key=lambda provider, alias: ("new-key", "http://127.0.0.1:8002" if provider == "openrouter" else "", "vault")))
        with patch("dotchat.hermes._opener") as opener:
            with self.assertRaises(HermesError) as changed:
                paperclip_engine.make_clients(room)
            self.assertEqual(changed.exception.kind, "endpoint_changed")
            opener.assert_not_called()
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
            preferred_agent_provider=lambda: "openai",
            get_api_key=lambda *_: ("fixture-key", "", "fixture"),
            members={
                "brais": {"name": "Brais", "profile": "review", "provider": "openai", "avatar": "B", "color": "#fff",
                          "model": "gpt-5.2", "instructions": "Comprueba la regresión.", "version": 1},
                "sofia": {"name": "Sofia", "profile": "ux", "provider": "openai", "avatar": "S", "color": "#eee",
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
                state=lambda: ({}, {"config": {"target": "main", "brief": {}}}),
                save=lambda: None, event=lambda *args, **kwargs: None,
            )
            store.rooms[room_id] = room
            return room

        profile = {"id": "review", "mid": "brais", "name": "Revisión técnica",
                   "responsibility": "Valida el alcance", "deliverable": "Dictamen independiente",
                   "skills": ["Pruebas"], "phases": ["verify"]}
        first = make_room("room-1")
        second = make_room("room-2")

        with patch.object(client, "_request_json", side_effect=request), patch.object(
            paperclip_engine.teams, "describe_team", return_value={"profiles": [profile]}
        ), patch.object(paperclip_engine.teams, "complete_paperclip_roster", side_effect=lambda brief, profiles: profiles):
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

            first_agents["review"]["adapter"].pop("runtimeConfig")
            reviewer["runtimeConfig"] = {"other": "keep", "heartbeat": {"intervalSec": 600}}
            self.assertTrue(paperclip_engine.team_sync_needed(first))
            paperclip_engine.apply_pending_turn_provider(first, paperclip_client=client, hermes_client=hermes)
            self.assertFalse(reviewer["runtimeConfig"]["heartbeat"]["wakeOnDemand"])
            self.assertEqual(reviewer["runtimeConfig"]["heartbeat"]["intervalSec"], 600)
            self.assertEqual(reviewer["runtimeConfig"]["other"], "keep")

            store.members["brais"].update(name="BraisDos", instructions="", model="auto", version=2)
            self.assertTrue(paperclip_engine.team_sync_needed(first))
            paperclip_engine.sync_team(first, paperclip_client=client, hermes_client=hermes)
            self.assertEqual(first.d["paperclip"]["agent_map"]["review"]["agent_id"], reviewer_id)
            self.assertEqual(reviewer["name"], "BraisDos")
            self.assertNotIn("Comprueba la regresión.", reviewer["adapterConfig"]["instructions"])
            self.assertEqual(agents[second_agents["review"]["agent_id"]]["name"], "Brais")
            self.assertEqual(agents[unrelated["id"]], unrelated)
            self.assertEqual(len(create_keys), 4)

            active = {"state": "running", "active_run": {"run_id": "old-run", "provider": "openai"}}
            first.d["paperclip"]["active_task"] = active
            free = SimpleNamespace(base_url="https://openrouter.ai/api/v1")
            for room in (first, second):
                paperclip_engine.set_room_provider(room, "openrouter", requested_model="auto")
                paperclip_engine.sync_team(room, paperclip_client=client, hermes_client=free)
            self.assertEqual(paperclip_engine.room_llm_provider(first), "openai")
            self.assertIn("pending_provider_sync", first.d["paperclip"])
            self.assertNotIn("pending_provider_sync", second.d["paperclip"])
            self.assertEqual(reviewer["adapterType"], "hermes_gateway")
            active["active_run"] = None
            paperclip_engine.apply_pending_turn_provider(first, paperclip_client=client, hermes_client=free)
            self.assertEqual(reviewer["adapterType"], "process")
            self.assertEqual(reviewer["adapterConfig"]["dotchatEndpoint"], free.base_url)
            self.assertNotIn("apiKey", reviewer["adapterConfig"])
            self.assertEqual(reviewer["metadata"]["dotchat_requested_provider"], "openrouter")
            self.assertTrue(reviewer["metadata"]["dotchat_model"].endswith(":free"))
            self.assertEqual(paperclip_engine.room_llm_provider(first), "openrouter")
            nvidia = NvidiaNemotronClient(api_key="fixture-nvidia")
            paperclip_engine.set_room_provider(first, "nvidia", requested_model="auto")
            with patch.object(nvidia, "models", return_value=[NVIDIA_DEFAULT_MODEL]):
                paperclip_engine.apply_pending_turn_provider(first, paperclip_client=client, hermes_client=nvidia)
            self.assertEqual(reviewer["adapterType"], "process")
            self.assertEqual(reviewer["adapterConfig"]["dotchatEndpoint"], NVIDIA_BASE_URL)
            self.assertEqual(reviewer["metadata"]["dotchat_requested_provider"], "nvidia")
            self.assertEqual(reviewer["metadata"]["dotchat_model"], NVIDIA_DEFAULT_MODEL)
            self.assertEqual(reviewer["name"], "BraisDos")
            self.assertFalse(reviewer["runtimeConfig"]["heartbeat"]["wakeOnDemand"])
            self.assertNotIn("fixture-nvidia", str(reviewer))
            self.assertEqual(paperclip_engine.room_master_model(first), NVIDIA_DEFAULT_MODEL)
            gateway = NvidiaHermesClient(base_url="http://127.0.0.1:8642", api_key="fixture-private-gateway")
            paperclip_engine.bind_turn_profile(first, client, gateway, first_agents["review"], NVIDIA_DEFAULT_MODEL)
            self.assertEqual(reviewer["adapterType"], "process")
            self.assertEqual(reviewer["adapterConfig"]["dotchatEndpoint"], gateway.base_url)
            self.assertNotIn("fixture-private-gateway", str(reviewer))
            for room in (first, second):
                paperclip_engine.set_room_provider(room, "openai", requested_model="auto")
                paperclip_engine.apply_pending_turn_provider(room, paperclip_client=client, hermes_client=hermes)
                self.assertNotIn("pending_provider_sync", room.d["paperclip"])
                self.assertEqual(room.d["paperclip"]["agent_map"]["review"]["adapter"]["adapterType"], "hermes_gateway")
            self.assertFalse(reviewer["adapterConfig"]["model"].endswith(":free"))
