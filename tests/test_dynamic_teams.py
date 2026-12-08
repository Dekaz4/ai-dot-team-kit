"""Local Git fixtures only. No real identities, credentials or model calls."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from dotchat.gitops import git
from dotchat.store import AGENT_TEMPLATES, StoreDB
from dotchat import teams
from dotkit.cli import dispatch
from dotkit.config import plan_for
from dotkit.selection import CATALOG, TeamBudgetError, select_team


class AutomaticTeams(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="dotteam-")
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        self.db = StoreDB(self.base / "session")
        self.addCleanup(self.db.close)

    def project(self, name, files):
        repo = self.base / name
        repo.mkdir()
        git(repo, "init", "-b", "main")
        for path, text in files.items():
            dest = repo / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf8")
        git(repo, "add", "--", *files)
        git(repo, "commit", "-m", "base")
        return repo

    def test_managed_team_refreshes_once_when_scope_changes(self):
        repo = self.project("scope", {"README.md":"Guía de uso"})
        room = self.db.register_or_adopt(repo)
        (repo/"ui.html").write_text("<form><button>Guardar</button></form>")
        git(repo,"add","ui.html")
        git(repo,"commit","-m","new client")
        teams.refresh_if_changed(room)
        self.assertIn("frontend", room.status()["available"])
        self.assertEqual(room.d["team_scan"], git(repo,"rev-parse","HEAD"))
        before = room.status()["state_commit"], list(room.d["members"])
        teams.refresh_if_changed(room)
        self.assertEqual(before, (room.status()["state_commit"], room.d["members"]))

    def test_analysis_reuses_a_shared_openai_connection_for_new_profiles(self):
        repo = self.project("shared-connection", {"view.html": "<form><button>Guardar</button></form>"})
        room = self.db.register_or_adopt(repo)
        self.db.set_api_key("openai", "sk-proj-test1234567890", alias="EQUIPO")
        for mid in room.d["members"]:
            self.db.update_member(mid, provider="openai", model="gpt-5-mini", alias="EQUIPO")
        (repo / "worker.py").write_text("import subprocess\nsubprocess.run(['worker'])\n", encoding="utf-8")
        git(repo, "add", "worker.py")
        git(repo, "commit", "-m", "process worker")

        teams.reassess(room)
        profiles = {self.db.members[mid]["profile"]: self.db.members[mid] for mid in room.d["members"]}
        self.assertEqual(profiles["frontend"]["model"], "gpt-5-mini")
        self.assertEqual((profiles["systems"]["provider"], profiles["systems"]["alias"], profiles["systems"]["model"]),
                         ("openai", "EQUIPO", "auto"))

    def test_explicit_analysis_repairs_legacy_cards_without_changing_project_authority(self):
        repo = self.project("chat", {"view.html": "<button>Guardar</button>"})
        inspection = dispatch(repo, "inspect", target="main")
        brief = teams.build_brief(repo, "Chat", inspection, "main")
        brief["catalog"]["chat-local"] = dict(deepcopy(CATALOG["backend"]), name="Chat local",
                                              skills=["frontend", "backend", "systems"], phases=["execute"])
        brief["require"] = ["chat-local"]
        dispatch(repo, "adopt", {"op": "legacy-base", "brief": brief})
        room = self.db.register_or_adopt(repo)
        config = room.state()[1]["config"]
        plan = plan_for(config, ["frontend"])
        original = teams.bindings_for(room, plan)
        self.assertEqual(set(original), {"chat-local", "review"})
        self.db.update_member(original["review"], instructions="Revisa el caso de teclado primero.",
                              model="fijo", provider="bridge", alias="QA", avatar="🧪", color="#115577")
        reviewer = deepcopy(self.db.members[original["review"]])
        legacy = {}
        for template in AGENT_TEMPLATES:
            if template["profile"] in ("product", "frontend", "security"):
                mid = self.db.member(template["name"], "chat-local", "openai", "EQUIPO", "auto",
                                     template["instructions"], avatar=template["avatar"], color=template["color"])
                legacy[template["profile"]] = mid
                room.attach(mid)
        teams.refresh_if_changed(room)
        self.assertTrue(all(self.db.members[m]["profile"] == "chat-local" for m in legacy.values()))
        room.d["permission"] = {"message": 1}
        info = teams.reassess(room, configure_agents=True)["agent_setup"]
        self.assertEqual((info["updated"], info["created"], info["total"], info["preserved"]), (3, 0, 5, 2))
        self.assertEqual(room.d["agent_setup"], info)
        self.assertIsNone(room.d["permission"])
        for role, mid in legacy.items():
            card = self.db.members[mid]
            self.assertEqual(card["profile"], role)
            self.assertIn(CATALOG[role]["deliverable"], card["instructions"])
            self.assertEqual((card["provider"], card["alias"], card["model"]), ("openai", "EQUIPO", "auto"))
        self.assertEqual(self.db.members[original["review"]], reviewer)
        self.assertEqual(teams.bindings_for(room, plan), original)
        self.assertEqual(set(room.status()["available"]), set(original))
        before = deepcopy(self.db.members)
        info = teams.reassess(room, configure_agents=True)["agent_setup"]
        self.assertEqual((info["updated"], info["preserved"]), (0, 5))
        self.assertEqual(self.db.members, before)

    def test_explicit_analysis_reuses_shared_template_locally_before_filling_vacancies(self):
        first = self.db.register_or_adopt(self.project("first", {"view.html": "<p>Texto</p>"}),
                                          attach_starter_team=False)
        second = self.db.register_or_adopt(self.project("second", {"guide.md": "Texto"}),
                                           attach_starter_team=False)
        template = next(t for t in AGENT_TEMPLATES if t["profile"] == "frontend")
        shared = self.db.member("Sofia", "invitado", provider="free", instructions=template["instructions"],
                                avatar="🌻", color="#124578")
        first.attach(shared)
        second.attach(shared)
        unchanged = deepcopy(self.db.members[shared])
        first.d.update(draft={"message": 12}, permission={"message": 12})
        setup = teams.reassess(first, configure_agents=True)["agent_setup"]
        self.assertEqual((setup["created"], setup["updated"], setup["total"]), (1, 1, 2))
        self.assertIsNone(first.d["draft"])
        self.assertIsNone(first.d["permission"])
        self.assertEqual(second.d["members"], [shared])
        self.assertEqual(self.db.members[shared], unchanged)
        cards = {self.db.members[m]["profile"]: self.db.members[m] for m in first.d["members"]}
        self.assertEqual(set(cards), {"frontend", "review"})
        sofia = cards["frontend"]
        self.assertNotEqual(sofia["id"], shared)
        self.assertEqual((sofia["name"], sofia["avatar"], sofia["color"]), ("Sofia", "🌻", "#124578"))
        self.assertEqual(sofia["provider"], "free")
        self.assertIn("UX/UI", sofia["instructions"])
        self.assertIn("independiente", cards["review"]["instructions"])
        first.d.update(draft={"message": 14}, permission={"message": 14})
        first.new_discussion()
        self.assertIsNone(first.d["draft"])
        self.assertIsNone(first.d["permission"])

    def test_analysis_updates_size_without_replacing_explicit_models(self):
        repo = self.project("analysis-scale", {"module0/app.py": "value = 1\n"})
        room = self.db.register_or_adopt(repo)
        before = room.state()[1]["config"]
        self.assertEqual(before["brief"]["complexity"], "low")
        mid = room.d["members"][0]
        self.db.update_member(mid, provider="openai", model="gpt-5-mini", alias="EQUIPO")
        saved = deepcopy(self.db.members[mid])
        for index in range(1, 12):
            path = repo / f"module{index}" / "app.py"
            path.parent.mkdir()
            path.write_text("value = 1\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "more modules of the same kind")

        teams.reassess(room)
        cfg = room.state()[1]["config"]
        self.assertEqual(cfg["brief"]["needs"], before["brief"]["needs"])
        self.assertEqual(cfg["brief"]["complexity"], "high")
        self.assertEqual(cfg["inspected"], git(repo, "rev-parse", "HEAD"))
        self.assertEqual(self.db.members[mid], saved)

    def test_capacity_change_requires_approval_of_the_current_minimum(self):
        repo = self.project("planning", {"view.html": "<form><button>Guardar</button></form>"})
        inspection = dispatch(repo, "inspect", target="main")
        brief = teams.build_brief(repo, "Proyecto", inspection, "main")
        brief.update(budget=3, require=["review"], prefer=["frontend"], exclude=["graphics"])
        dispatch(repo, "adopt", {"op": "planning-base", "brief": brief})
        room = self.db.register_or_adopt(repo)
        original_status, original = room.state()
        (repo / "worker.py").write_text("import subprocess\nsubprocess.run(['worker'])\n")
        git(repo, "add", "worker.py")
        git(repo, "commit", "-m", "process worker")

        teams.refresh_if_changed(room)
        self.assertEqual(room.state()[1]["config"], original["config"])
        self.assertEqual(room.status()["state_commit"], original_status["state_commit"])
        self.assertEqual(room.d["team_scan"], git(repo, "rev-parse", "HEAD"))
        notices = [event for event in room.events() if "unidades de planificación" in event["text"]]
        self.assertEqual(len(notices), 1)
        teams.refresh_if_changed(room)
        self.assertEqual([event for event in room.events() if "unidades de planificación" in event["text"]], notices)

        for capacity in (None, 5.0, "5", 6):
            with self.subTest(capacity=capacity), self.assertRaises(TeamBudgetError) as raised:
                teams.reassess(room, capacity=capacity)
            self.assertEqual((raised.exception.budget, raised.exception.minimum), (3, 5))
            self.assertEqual(str(raised.exception), "Presupuesto insuficiente (3). Coste mínimo viable: 5.")
            self.assertEqual(room.state()[1]["config"], original["config"])
        result = teams.reassess(room, capacity=5)
        self.assertEqual(result["budget"], 5)
        self.assertEqual(set(room.status()["available"]), {"frontend", "systems", "review"})
        updated = room.state()[1]["config"]
        for preference in ("require", "prefer", "exclude"):
            self.assertEqual(updated["brief"][preference], brief[preference])
        self.assertEqual(updated["limits"], original["config"]["limits"])
        self.assertTrue(dispatch(repo, "validate")["valid"])

    def test_docs_only_names_and_unused_dependencies_do_not_invent_roles(self):
        root = self.project("game-mobile-backend", {"README.md": "Objetivo de la guía", "package.json": '{"dependencies":{"stripe":"latest"}}'})
        room = self.db.register_or_adopt(root)
        self.assertEqual(set(room.status()["available"]), {"docs", "review"})
        self.assertEqual(len(room.d["members"]), 2)
        self.assertEqual(set(teams.describe_team(room)["needs"]), {"docs"})
        self.assertEqual(len(teams.SPECIALTIES), 100)
        self.assertFalse(room.status()["running"])

    def test_scans_beyond_initial_samples_avoids_secrets_and_selects_one_writer(self):
        files = {f"module/x{i:03}.py": "k = 42\n" for i in range(40)}
        files.update({"module/zz.py": "import sqlite3\ncon=sqlite3.connect('orders.db')\n",
                      "app/views.html": "<form></form>",
                      "worker/tasks.py": "import subprocess\nsubprocess.run(['worker'])\n",
                      "gateway/api.py": "app = FastAPI()\nstripe.PaymentIntent.create()\n",
                      "feedback/events.js": "const source = new EventSource('/feed');",
                      "credentials.py": "NavMeshAgent()\n",
                      "test_game.py": "import pygame\npygame.init()\n",
                      "sample.py": 'regex = r"MonoBehaviour"\n# import SwiftUI\n'})
        repo = self.project("shop", files)
        room = self.db.register_or_adopt(repo)
        st, state = room.state()
        self.assertTrue({"frontend", "backend", "systems", "pagos", "transacciones-sqlite",
                         "transmision-de-eventos-sse", "review"} <= set(st["available"]))
        self.assertTrue({"game", "mobile", "navegacion-y-rutas", "graphics"}.isdisjoint(st["available"]))
        self.assertEqual(len(room.d["members"]), len(st["available"]))
        before = list(room.d["members"])
        self.assertIs(self.db.register_or_adopt(repo), room)
        self.assertEqual(before, room.d["members"])
        self.assertTrue(all(self.db.members[k]["provider"] == "openai" for k in before))
        b = state["config"]["brief"]
        self.assertIn("module/zz.py", b["work"]["transacciones-sqlite"]["reason"])
        self.assertTrue(any("parcial" in t for t in b["evidence"]))
        needs = teams.task_needs(room, {"path": "module/zz.py", "fact": "error de conexión"})
        self.assertEqual(needs, ["transacciones-sqlite"])
        plan = plan_for(state["config"], needs)
        mapping = teams.bindings_for(room, plan)
        self.assertEqual(set(mapping), {"transacciones-sqlite", "review"})
        self.assertEqual(len(set(mapping.values())), 2)

    def test_ux_graphics_and_independent_room_settings(self):
        left = self.db.register_or_adopt(self.project("a", {"view.html": "<p>Hola</p>"}), objective="Mejorar la usabilidad sin crear iconos")
        right = self.db.register_or_adopt(self.project("b", {"view.html": "<p>Hola</p>"}), objective="Crear iconos para el menú")
        self.assertIn("ux", left.status()["available"])
        self.assertNotIn("graphics", left.status()["available"])
        self.assertIn("graphics", right.status()["available"])
        self.assertTrue(set(left.d["members"]).isdisjoint(right.d["members"]))
        one = next(x for x in left.d["members"] if self.db.members[x]["profile"] == "ux")
        right.attach(one)
        copied = teams.isolate_member(right, one)
        self.assertNotEqual(copied, one)
        self.db.update_member(copied, name="Nueva")
        self.assertNotEqual(self.db.members[one]["name"], "Nueva")
        self.assertEqual(teams.isolate_member(right, copied), copied)
        old = list(right.d["members"])
        result = teams.reassess(right, "Crear iconos para el menú y mejorar la accesibilidad")
        self.assertTrue(set(old).issubset(right.d["members"]))
        self.assertIn("accesibilidad", result["needs"])
        self.assertTrue(dispatch(right.root, "validate")["valid"])

    def test_read_only_consult_is_deduplicated_and_admitted_only_between_tasks(self):
        repo = self.project("design", {"view.html": "<p>Hola</p>"})
        room = self.db.register_or_adopt(repo)
        config = room.state()[1]["config"]
        plan = plan_for(config, ["frontend"])
        room.start("Prueba", ["Verificar la vista"], ["frontend"], "view.html", teams.bindings_for(room, plan))
        head = room.status()["state_commit"]
        first = teams.prepare_specialist(room, "SQLite", "Hay dos escritores", "¿Qué transacción había?", requester="Uno", persistent=True)
        second = teams.prepare_specialist(room, "transacciones SQLite", "Duplicado", "Qué transacción había", requester="Dos")
        self.assertIs(second, first)
        self.assertNotIn(first["mid"], room.d["members"])
        self.assertEqual(first["state"], "queued")
        self.assertTrue(first["read_only"])
        self.assertEqual(first["sha"], room.status()["task"]["head"])
        self.assertEqual(room.status()["state_commit"], head)
        self.assertEqual(len(teams.describe_team(room)["specialists"]), 1)
        first["state"] = "done"
        with self.assertRaisesRegex(ValueError, "entre tareas"):
            teams.apply_pending(room)
        with self.assertRaisesRegex(ValueError, "entre tareas"):
            teams.reassess(room)
        self.assertEqual(room.status()["state_commit"], head)
        with self.assertRaises(ValueError):
            teams.prepare_specialist(room, "review", "Quiero cambiar", "¿Otra revisión?")

    def test_persist_custom_role_without_publishing_conversation_or_increasing_budget(self):
        room = self.db.register_or_adopt(self.project("shop", {"app.py": "def load(): return 10\n"}))
        original = room.state()[1]["config"]
        item = teams.prepare_specialist(room, "Normalización de inventarios", "Consulta interna de Diego",
                                        "¿Cómo se comparan los importes?", persistent=True)
        item["state"] = "done"
        self.assertEqual(teams.apply_pending(room), [item["profile"]])
        self.assertEqual(teams.apply_pending(room), [])
        self.assertIn(item["mid"], room.d["members"])
        self.assertIn(item["profile"], room.status()["available"])
        self.assertNotIn("Consulta interna", git(room.root, "show", "team-state:.team/TEAM.md"))
        self.assertEqual(room.state()[1]["config"]["brief"]["budget"], original["brief"]["budget"])
        self.assertTrue(dispatch(room.root, "validate")["valid"])

    def test_equivalent_optional_profiles_do_not_multiply_search(self):
        skills = [f"special{i}" for i in range(12)]
        profiles = {}
        for skill in skills:
            for j in range(5):
                profiles[f"{skill}-{j}"] = dict(deepcopy(CATALOG["backend"]), skills=[skill], cost=5-j)
        result = select_team(dict(project="Módulos", objective="Revisar módulos", needs=skills, task_needs=skills[:1],
                                  evidence=["Doce módulos independientes"], risk="medium", complexity="high",
                                  tools=[], constraints=[], budget=13, catalog=profiles))
        self.assertEqual(set(result["profiles"]), {"review", *(k+"-4" for k in skills)})
        self.assertEqual(result["cost"], 13)
        self.assertFalse(result["warnings"])


if __name__ == "__main__":
    unittest.main()
