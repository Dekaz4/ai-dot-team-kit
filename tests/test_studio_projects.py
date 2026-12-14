"""End-to-end local acceptance, including isolated Git state and a persisted invoice."""
from pathlib import Path
import os
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, Request

from dotchat import studio_projects as studio, studio_templates as templates
from dotchat.gitops import git
from dotchat.store import StoreDB


class StudioProjectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "chat"
        self.env = patch.dict(os.environ, {"DOTCHAT_PROJECTS_DIR": str(self.root / "products")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.db = StoreDB(self.home)
        self.addCleanup(lambda: self.db.close())
        self.addCleanup(studio.stop_all)

    def test_only_explicit_new_product_requests_change_destination(self):
        for text in ["Crea una app de facturas", "Quiero crear una aplicación", "@equipo, cread un juego de coches",
                     "Desarrollad una página web para mi negocio", "Necesito una herramienta de consola"]:
            with self.subTest(text=text):
                self.assertTrue(studio.matches_request(None, text))
        for text in ["No crees una app", "¿Cómo va?", "¿Qué app harías?", "Arreglad este error y haced un commit",
                     "Añade facturación a esta aplicación", "Crea una app dentro de este repositorio",
                     "Crea una web #carpeta/index.html", "Crea un proyecto #app.py",
                     "Crea una aplicación en este proyecto", "Mejora este proyecto", "Crea una web https://github.com/x/y"]:
            with self.subTest(text=text):
                self.assertFalse(studio.matches_request(None, text))

    def test_from_chat_create_reopen_repeat_and_refuse_changed_app(self):
        repo = self.root / "original"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "main.py").write_text("print('original')\n", encoding="utf-8")
        git(repo, "add", "--", "main.py")
        git(repo, "commit", "-qm", "original")
        source = self.db.register_or_adopt(str(repo), engine="paperclip", attach_starter_team=False)
        source.d["external_provider_consents"] = {"nvidia_build": {"approved": True}}
        source.save()
        (repo / "main.py").write_bytes(b"unfinished user work\n")
        original = (git(repo, "show-ref"), git(repo, "status", "--porcelain"))
        draft = studio.handle_request(source, "Quiero crear una aplicación", message_id=1)
        self.assertEqual(draft["action"], "clarify_project")
        self.assertFalse((self.root / "products").exists())
        self.assertFalse(studio.matches_request(source, "¿Y ahora?"))
        text = "Para guardar facturas de mis clientes"
        self.assertTrue(studio.matches_request(source, text))
        self.assertFalse(studio.matches_request(source, text, origin_channel="dekaz"))
        result = studio.handle_request(source, text, message_id=2, request_id="once")
        self.assertEqual(result["action"], "project_created")
        self.assertNotIn("studio_draft", source.d)
        self.assertEqual(original, (git(repo, "show-ref"), git(repo, "status", "--porcelain")))
        self.assertEqual((repo / "main.py").read_bytes(), b"unfinished user work\n")
        room = self.db.rooms[result["room_id"]]
        self.assertNotEqual(source.id, room.id)
        self.assertEqual(room.engine(), "paperclip")
        self.assertFalse(room.d.get("external_provider_consents"))
        self.assertEqual(git(room.root, "remote"), "")
        self.assertEqual(result["project"]["status"], "verified")
        self.assertEqual(result["project"]["sha"], git(room.root, "rev-parse", "HEAD"))
        self.assertTrue(studio.verify_artifact(room))
        self.assertLessEqual(len(result["project"]["paths"]), 5)

        client = build_opener(ProxyHandler({}))
        first = studio.launch_project(room)["url"]
        self.assertEqual(first, studio.launch_project(room)["url"])
        self.assertTrue(first.startswith("http://127.0.0.1:"))
        data = {"client": "Ana <C>", "description": ["Papel", "Tinta"], "units": ["3", "2"], "price": ["0,1", "0.05"]}
        payload = urlencode(data, doseq=True).encode()
        with self.assertRaises(HTTPError) as forbidden:
            client.open(Request(first + "guardar", payload, {"Origin": "https://example.invalid"}), timeout=3)
        self.assertEqual(forbidden.exception.code, 403)
        forbidden.exception.close()
        for bad in ["-3", "1.001", "NaN", "1e2"]:
            with self.assertRaises(HTTPError) as invalid:
                client.open(first + "guardar", urlencode({**data, "price": [bad, "2"]}, doseq=True).encode(), timeout=3)
            self.assertEqual(invalid.exception.code, 400)
            invalid.exception.close()
        with client.open(first + "guardar", payload, timeout=3) as page:
            self.assertEqual(page.url, first + "1")
            self.assertIn("0,40 €", page.read().decode())
        studio.stop_project(room)
        self.db.close()
        self.db = StoreDB(self.home)
        source = self.db.rooms[source.id]
        self.assertTrue(studio.has_receipt(source, "once"))
        self.assertFalse(studio.has_receipt(source, "once", "dekaz"))
        self.assertEqual(studio.handle_request(source, "Quiero crear una aplicación", message_id=1), draft)
        self.assertNotIn("studio_draft", source.d)
        repeated = studio.handle_request(source, text, message_id=2, request_id="once")
        self.assertEqual(repeated["room_id"], room.id)
        self.assertEqual(len(self.db.rooms), 2)
        room = self.db.rooms[room.id]
        self.assertEqual(len([e for e in source.events() if e.get("project_room_id") == room.id]), 1)
        self.assertEqual(len([e for e in room.events() if e.get("human")]), 1)
        second = studio.launch_project(room)["url"]
        self.assertNotEqual(first, second)
        with client.open(second + "1", timeout=3) as page:
            html = page.read().decode()
            self.assertIn("Ana &lt;C&gt;", html)
            self.assertIn("0,40 €", html)
        self.assertEqual(studio.public_manifest(room)["status"], "verified")
        with patch.object(studio, "git", side_effect=AssertionError("No hagas Git en cada delta")):
            self.assertEqual(studio.public_manifest(room)["status"], "verified")
        db = sqlite3.connect(Path(room.root) / "facturas.sqlite")
        try:
            self.assertEqual(db.execute("SELECT units,cents FROM items ORDER BY rowid").fetchall(), [(3, 10), (2, 5)])
        finally:
            db.close()
        self.assertEqual(git(room.root, "status", "--porcelain"), "")
        folder = Path(room.root)
        app = folder / "app.py"
        original_app = app.read_bytes()
        app.write_bytes(b"raise SystemExit()\n")
        self.assertFalse(studio.verify_artifact(room))
        self.assertEqual(studio.public_manifest(room)["status"], "pending")
        self.assertNotIn(room.root, studio._servers)
        with self.assertRaises(ValueError):
            studio.launch_project(room)

        def closed_task(path, reviewer="independent"):
            git(room.root, "add", "--", path)
            git(room.root, "commit", "-qm", "test fixture")
            sha = git(room.root, "rev-parse", "HEAD")
            room.d["paperclip"].setdefault("history", []).append(dict(
                target="main", state="closed", integrated_sha=sha, approved_sha=sha, head_sha=sha,
                implementer=dict(agent_id="author"), reviewer=dict(agent_id=reviewer),
                approvals=[dict(sha=sha, reviewer_id=reviewer, decision="approve")],
                deliveries=[dict(sha=sha, tests=dict(ok=True, summary="Prueba de integración"))],
                criteria=["Criterio de " + path]))
            return sha

        # A reviewed documentation change can keep using the identical trusted app.
        app.write_bytes(original_app)
        (folder / "README.md").write_bytes(b"Documentacion actualizada\n")
        docs_sha = closed_task("README.md")
        self.assertEqual(studio.public_manifest(room)["sha"], docs_sha)
        self.assertEqual(studio.launch_project(room)["sha"], docs_sha)
        # A modified script, even reviewed, must never be imported or executed by the launcher.
        app.write_bytes(b"raise SystemExit()\n")
        closed_task("app.py", reviewer="author")
        no_review = studio.public_manifest(room)
        self.assertFalse(no_review.get("code_updated"))
        self.assertNotIn(room.root, studio._servers)
        app.write_bytes(b"raise SystemExit('changed')\n")
        new_sha = closed_task("app.py")
        updated = studio.public_manifest(room)
        self.assertEqual(updated["status"], "pending")
        self.assertTrue(updated["code_updated"])
        self.assertEqual(updated["sha"], new_sha)
        self.assertEqual(updated["criteria"], ["Criterio de app.py"])
        self.assertEqual(updated["run_command"], "python -I -B app.py")
        self.assertEqual(updated["open_mode"], "none")
        self.assertFalse(updated["tests"]["ok"])
        self.assertEqual(room.d["studio_project"]["sha"], result["project"]["sha"])
        with self.assertRaises(ValueError):
            studio.launch_project(room)

    def test_recover_after_git_before_registration_and_ignore_old_draft_on_restart(self):
        result = studio.handle_request(None, "Quiero crear una aplicación móvil", message_id=1, store=self.db, force=True)
        self.assertEqual(result["action"], "clarify_project")
        self.assertIsNone(result["room_id"])
        text = "Un script para inventariar una carpeta"
        with patch.object(self.db, "register_or_adopt", side_effect=RuntimeError("interrupción")):
            with self.assertRaises(RuntimeError):
                studio.handle_request(None, text, message_id=2, store=self.db, force=True, restart=True)
        folder, = (self.root / "products").iterdir()
        head = git(folder, "rev-parse", "HEAD")
        self.db.close()
        self.db = StoreDB(self.home)
        result = studio.handle_request(None, text, message_id=2, store=self.db, force=True, restart=True)
        self.assertEqual(result["project"]["kind"], "cli")
        self.assertTrue(result["project"]["tests"]["ok"])
        self.assertEqual(result["project"]["sha"], head)
        self.assertEqual(result["project"]["objective"], text)
        self.assertEqual(list((self.root / "products").iterdir()), [folder])
        with self.assertRaises(ValueError):
            studio.create_project(self.db, "Objetivo distinto", request_id=2)

    def test_existing_or_nested_destination_and_secrets_are_rejected(self):
        repo = self.root / "original"
        repo.mkdir()
        (repo / ".git").mkdir()
        with self.assertRaises(ValueError):
            studio.create_project(self.db, "Juego de coches", request_id="bad", project_root=repo / "new")
        self.assertFalse((repo / "new").exists())
        with self.assertRaises(ValueError):
            studio.create_project(self.db, "Página para sk-" + "0" * 24, request_id="secret")
        key = studio._identity(None, "collision", "master")
        occupied = self.root / "products" / ("dp-facturas-" + key[-12:])
        occupied.mkdir(parents=True)
        (occupied / "app.py").write_bytes(b"keep me")
        with self.assertRaises(ValueError):
            studio.create_project(self.db, "App de facturas", request_id="collision")
        self.assertEqual((occupied / "app.py").read_bytes(), b"keep me")
        self.assertFalse((occupied / ".git").exists())

    def test_unimplemented_product_and_absent_browser_do_not_claim_success(self):
        for text in ["Juego de cartas", "Aplicación móvil Android para facturas", "App de escritorio"]:
            spec, content = templates.starter(text)
            self.assertEqual(spec["kind"], "scaffold")
            self.assertFalse(templates.verify_starter(spec, content)["ok"])
            self.assertEqual(spec["open_mode"], "none")
        with patch.object(templates, "browser_path", return_value=None):
            spec, content = templates.starter("Web para aprender")
            self.assertFalse(templates.verify_starter(spec, content)["ok"])

    def test_preview_of_an_update_requires_browser_proof_of_the_reviewed_commit(self):
        root = self.root / "game"
        root.mkdir()
        git(root, "init", "-q", "-b", "main")
        (root / "index.html").write_bytes(b"<html>Updated</html>\n")
        git(root, "add", "--", "index.html")
        git(root, "commit", "-qm", "updated")
        revision = git(root, "rev-parse", "HEAD")
        receipt = dict(kind="game", artifact="index.html", status="verified", sha="a"*40, path=str(root),
                       hashes={"index.html": "b"*64}, tests={"ok": True}, criteria=["Conducir"])
        tests = dict(ok=True, summary="Sintaxis HTML", sha=revision)
        task = dict(target="main", state="closed", integrated_sha=revision, approved_sha=revision, head_sha=revision,
                    implementer=dict(agent_id="a"), reviewer=dict(agent_id="b"),
                    approvals=[dict(sha=revision, reviewer_id="b", decision="approve")],
                    deliveries=[dict(sha=revision, tests=tests)])
        room = SimpleNamespace(root=str(root), d={"studio_project": receipt, "paperclip": {"history": [task]}})
        self.assertEqual(studio.public_manifest(room)["status"], "pending")
        tests["behavior"] = {"index.html": dict(ok=True, tested=True, summary="Movimiento y reinicio")}
        self.assertEqual(studio.public_manifest(room, refresh=True)["open_mode"], "preview")
        # A reviewed first milestone supersedes the empty project's README.
        receipt.update(kind="scaffold", artifact="README.md")
        task.update(path="index.html", allowed_paths=["index.html", "game.js"])
        manifest = studio.public_manifest(room, refresh=True)
        self.assertEqual(manifest["artifact"], "index.html")
        self.assertEqual(manifest["open_mode"], "preview")
        tests["sha"] = "b"*40
        self.assertEqual(studio.public_manifest(room, refresh=True)["status"], "pending")

    @unittest.skipUnless(templates.browser_path(), "Se necesita Chromium para comprobar la navegación.")
    def test_invoice_form_in_browser(self):
        from dotchat.studio_invoices import make_server, invoice_page
        database = self.root / "sample.sqlite"
        with make_server(database):
            page = invoice_page(database, "/example/")
        probe = """<script>
            const form = document.querySelector("form");
            form.elements["client"].value = 'Ana';
            document.querySelector("#more").click();
            const fields = document.querySelectorAll(".item");
            for (const field of fields) {
                field.querySelector("[name=price]").value = "0,1";
                field.querySelector("[name=description]").value = "A";
            }
            fields[1].querySelector("[name=units]").value = "2";
            form.querySelector("#items").dispatchEvent(new Event('input'));
            const valid = form.querySelector("output").value === '0,30 €' && form.checkValidity();
            fields[0].querySelector("button").click();
            if (valid && form.querySelectorAll(".item").length === 1 &&
                form.querySelector("output").value === '0,20 €') document.body.dataset.tested = 'yes';
        </script>"""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
            self.assertTrue(templates._browser_check(Path(temp), page, probe))

    @unittest.skipUnless(templates.browser_path(), "Se necesita Chromium para comprobar la navegación.")
    def test_web_and_driving_game_in_browser(self):
        for goal in ["Crea una página web para la escuela", "@equipo, cread un juego de coches"]:
            with self.subTest(goal=goal):
                spec, content = templates.starter(goal)
                self.assertEqual(spec["open_mode"], "preview")
                result = templates.verify_starter(spec, content)
                self.assertTrue(result["ok"], result)


if __name__ == "__main__":
    unittest.main()
