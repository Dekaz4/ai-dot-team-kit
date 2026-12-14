"""Studio roster and first-product detection on disposable repositories only."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from dotchat import dialogue_runner, studio_projects, teams
from dotchat.gitops import git
from dotchat.store import StoreDB


class StudioTeamRetention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = StoreDB(Path(tmp.name) / "chat")
        self.addCleanup(self.store.close)

    def create(self, goal="Aplicación para captar clientes"):
        self.room = studio_projects.create_project(self.store, goal, request_id="first")
        self.root = Path(self.room.root)
        self.assertEqual(self.room.d["studio_project"]["kind"], "scaffold")
        return teams.ensure_team(self.store, self.room)

    def commit(self, path, text):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        git(self.root, "add", "--", path)
        git(self.root, "commit", "-m", "actualizar " + path)
        return git(self.root, "rev-parse", "HEAD")

    def test_document_updates_keep_the_requested_platform_and_independent_reviewer(self):
        team = self.create("Una aplicación móvil para inventario")
        self.assertEqual(set(team), {"mobile", "review"})
        initial = deepcopy(self.room.d["studio_project"])
        self.store.update_member(team["mobile"], model="modelo-privado")
        self.commit("README.md", "Criterios del inventario")
        revision = self.commit("docs/alcance.md", "Registrar productos")
        teams.refresh_if_changed(self.room)
        self.assertTrue(teams.needs_studio_implementation(self.room, revision))
        for request in ("Revisa el código", "Busca mejoras", "¿Qué opináis del estado actual?"):
            self.assertTrue(dialogue_runner._product_inspection(self.room, revision, request))
        for request in ("Revisa el README.md", "Actualiza la documentación de la aplicación"):
            self.assertFalse(dialogue_runner._product_inspection(self.room, revision, request))
        self.assertEqual(self.room.d["studio_project"], initial)
        self.assertEqual(teams.ensure_team(self.store, self.room), team)
        self.assertEqual(self.store.members[team["mobile"]]["model"], "modelo-privado")
        self.assertEqual(self.room.state()[1]["config"]["brief"]["task_needs"], ["mobile"])
        self.assertNotEqual(team["mobile"], team["review"])

    def test_legacy_docs_roster_is_repaired_once_when_idle_without_unpinning(self):
        team = self.create()
        self.assertEqual(set(team), {"software", "review"})
        revision = self.commit("README.md", "Objetivo")
        # Reproduce the old analysis, which lost the scaffold context as soon as main moved.
        project = self.room.d.pop("studio_project")
        teams.reassess(self.room)
        self.room.d["studio_project"] = project
        docs = teams.ensure_team(self.store, self.room)
        self.assertEqual(set(docs), {"docs", "review"})
        self.assertEqual(self.room.d["team_scan"], revision)
        pc = self.room.d["paperclip"]
        pc["agent_map"] = {"docs": {"member_id": docs["docs"], "pinned": True}}
        pc["active_task"] = {"state": "paused"}
        teams.refresh_if_changed(self.room)
        self.assertNotIn(team["software"], self.room.d["members"])
        pc["active_task"] = None
        teams.refresh_if_changed(self.room)
        self.assertEqual(teams.ensure_team(self.store, self.room), team)
        self.assertIn(docs["docs"], self.room.d["members"])
        before = self.room.status()["state_commit"], list(self.room.d["members"])
        teams.refresh_if_changed(self.room)
        self.assertEqual(before, (self.room.status()["state_commit"], self.room.d["members"]))

    def test_read_only_probe_uses_only_the_requested_commit(self):
        self.create()
        revision = self.commit("README.md", "Alcance")
        (self.root / "app.py").write_text("print('hola')")
        snapshot = deepcopy(self.room.d)
        self.assertTrue(teams.needs_studio_implementation(self.room))
        self.assertFalse(teams.needs_studio_implementation(self.room, "--help"))
        self.assertFalse(teams.needs_studio_implementation(self.room, "f" * 40))
        self.assertEqual(self.room.d, snapshot)
        code = self.commit("app.py", "print('hola')")
        self.assertFalse(teams.needs_studio_implementation(self.room))
        self.assertFalse(teams.needs_studio_implementation(self.room, code))
        self.assertTrue(teams.needs_studio_implementation(self.room, revision))
        self.room.d.pop("studio_project")
        self.assertFalse(teams.needs_studio_implementation(self.room, revision))

    def test_documentation_as_the_product_does_not_hire_a_programmer(self):
        team = self.create("Redactar un manual para una aplicación móvil")
        self.assertEqual(set(team), {"docs", "review"})
        self.commit("README.md", "Manual")
        teams.refresh_if_changed(self.room)
        self.assertEqual(teams.ensure_team(self.store, self.room), team)
        self.assertFalse(teams.needs_studio_implementation(self.room))
        self.assertEqual(teams.reassess(self.room, "Aplicación de inventario")["needs"], ["software"])
        self.assertTrue(teams.needs_studio_implementation(self.room))
        self.assertEqual(teams.reassess(self.room, "Solo documentación")["needs"], ["docs"])
        self.assertFalse(teams.needs_studio_implementation(self.room))
