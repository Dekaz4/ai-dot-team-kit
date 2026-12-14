"""Local Studio destination selection on an isolated store, without calling any provider."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dotchat import studio_projects as studio
from dotchat.gitops import git
from dotchat.store import StoreDB


IDEA = "Aplicación para ganar dinero"
ORDER = "Crea un proyecto desde 0 para ganar dinero"


class StudioDestination(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home = root / "db"
        self.products = root / "products"
        self.enterContext(patch.dict(os.environ, {"DOTCHAT_PROJECTS_DIR": str(self.products)}))
        self.db = StoreDB(self.home)
        self.addCleanup(lambda: self.db.close())

    def create(self, text=IDEA, request_id="first"):
        result = studio.handle_request(None, text, message_id=None, request_id=request_id,
                                       force=True, store=self.db, restart=True)
        return self.db.rooms[result["room_id"]], result

    def test_scaffold_followups_and_replay_stay_in_current_room(self):
        room, created = self.create()
        self.assertEqual(created["action"], "project_created")
        self.assertEqual(created["message_id"], next(e["id"] for e in room.events() if e.get("human")))
        before = git(room.root, "show-ref")
        for i, text in enumerate([ORDER, IDEA, "quiero que lo hagas en este", "Hazlo aquí", "Hazlo en esta sala",
                                  ORDER + " aquí", ORDER + " en este proyecto", "@equipo, hacedlo aquí",
                                  "Quiero que lo hagas en este proyecto"]):
            with self.subTest(text=text):
                self.assertTrue(studio.matches_request(room, text))
                mid = room.human(text, request_id=str(i))
                result = studio.handle_request(room, text, message_id=mid, request_id=str(i))
                self.assertEqual(result["action"], "project_reused")
                self.assertEqual(result["room_id"], room.id)
                self.assertEqual(result["message_id"], mid)
                self.assertEqual(result["project"]["objective"], IDEA)
                self.assertTrue(studio.has_receipt(room, str(i)))
                self.assertFalse(studio.has_receipt(room, str(i), "dekaz"))
        count = len(room.events())
        self.db.close()
        self.db = StoreDB(self.home)
        room = self.db.rooms[room.id]
        self.assertEqual(studio.handle_request(room, text, message_id=mid, request_id=str(i)), result)
        self.assertEqual(len(room.events()), count)
        with self.assertRaises(ValueError):
            studio.handle_request(room, "Crea una aplicación para dibujar", message_id=mid, request_id=str(i))
        self.assertEqual(git(room.root, "show-ref"), before)
        self.assertEqual(list(self.products.iterdir()), [Path(room.root)])

    def test_old_scaffold_hint_updates_without_rewriting_history_or_readme(self):
        room, _ = self.create()
        spec = room.d["studio_project"]
        spec["next_step"] = "Escribe «Sigue» para preparar el primer hito con Hermes y OpenCode."
        original = dict(spec)
        readme = Path(room.root) / "README.md"
        data, events = readme.read_bytes(), room.events()
        self.assertIn("Si hace falta un permiso", studio.public_manifest(room)["next_step"])
        with patch.dict(room.d["paperclip"], {"active_task": {"id": "test"}}):
            self.assertIn("actividad", studio.public_manifest(room)["next_step"])
        self.assertEqual(spec, original)
        self.assertEqual(readme.read_bytes(), data)
        self.assertEqual(room.events(), events)

    def test_deduplicate_across_channels_but_not_explicit_separate_project(self):
        first, _ = self.create()
        first.d["external_provider_consents"] = {"nvidia_build": {"approved": True}}
        first.d["room_memory"] = "private context"
        first.save()
        request = "Crea otro proyecto para ganar dinero"
        mid = first.dekaz_message(request, request_id="same", dot_request=True)
        second = studio.handle_request(first, request, request_id="same", message_id=mid, origin_channel="dekaz")
        self.assertEqual(second["action"], "project_created")
        target = self.db.rooms[second["room_id"]]
        self.assertNotEqual(first.id, target.id)
        self.assertFalse(target.d.get("external_provider_consents"))
        self.assertNotIn("room_memory", target.d)
        self.assertEqual(next(e["origin_channel"] for e in target.events()
                              if e["id"] == second["message_id"]), "dekaz")
        for room in (first, target):
            mid = room.human(ORDER, request_id="same")
            result = studio.handle_request(room, ORDER, request_id="same", message_id=mid)
            self.assertEqual(result["room_id"], room.id)
        original = [room.events() for room in (first, target)]
        for _ in range(2):
            choice = studio.handle_request(None, ORDER, request_id="which", message_id=None,
                                           store=self.db, force=True)
            self.assertEqual(choice["action"], "clarify_destination")
            self.assertIsNone(choice["room_id"])
            self.assertEqual({r["id"] for r in choice["candidates"]}, {first.id, target.id})
            self.assertEqual({r["root"] for r in choice["candidates"]},
                             {Path(first.root).name, Path(target.root).name})
        self.assertEqual(len(self.db.rooms), 2)
        self.assertEqual(original, [room.events() for room in (first, target)])

    def test_concurrent_requests_both_resolve_to_one_project(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda i: self.create(ORDER, str(i))[1], range(2)))
        self.assertEqual({r["action"] for r in results}, {"project_created", "project_reused"})
        self.assertEqual(len({r["room_id"] for r in results}), 1)
        self.assertEqual(len(list(self.products.iterdir())), 1)

    def test_same_title_does_not_override_full_objective_or_choose_an_unrelated_repo(self):
        stem = "Crea una aplicación para gestionar los pedidos personalizados de clientes frecuentes de "
        left, _ = self.create(stem + "Madrid")
        right, _ = self.create(stem + "Lima", "second")
        self.assertNotEqual(left.id, right.id)
        self.assertEqual(left.d["studio_project"]["title"], right.d["studio_project"]["title"])
        original = right.events()
        result = studio.handle_request(left, stem + "Lima", message_id=4)
        self.assertEqual(result["room_id"], right.id)
        self.assertEqual(result["action"], "project_reused")
        self.assertIsNone(result["message_id"])
        self.assertEqual(right.events(), original)
        self.assertEqual(len(self.db.rooms), 2)
        for text in ("No lo hagas aquí", "Hazlo aquí #otro.py", "¿Lo hago aquí?", "Hazlo en otro proyecto",
                     "Crea una aplicación en este proyecto", "Crea un proyecto https://github.com/x/y"):
            self.assertFalse(studio.matches_request(left, text), text)
        with patch.dict(left.d, {"studio_project": None}):
            self.assertFalse(studio.matches_request(left, "Hazlo aquí"))
            self.assertIsNone(studio.handle_request(left, "Hazlo aquí", message_id=5))

    def test_normalization_keeps_distinct_platforms_and_non_ascii_names(self):
        key = studio._intent(IDEA)[0]
        for text in (ORDER, "Cread una app desde cero para ganar dinero", "Quiero una aplicación de ganar dinero"):
            self.assertEqual(studio._intent(text), (key, False))
        for text in ("Crea una API para ganar dinero", "Crea una app para ganar dinero en iOS",
                     "Crea un juego para ganar dinero", "Crea una app para ganar dinero 東京"):
            self.assertNotEqual(studio._intent(text)[0], key)
        for text in ("Crea otra app para ganar dinero", "Crea un proyecto separado para ganar dinero",
                     "Crea otra copia de la aplicación para ganar dinero"):
            self.assertTrue(studio.is_creation_request(text))
            self.assertEqual(studio._intent(text), (key, True))
