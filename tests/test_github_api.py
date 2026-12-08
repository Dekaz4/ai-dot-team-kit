"""Exercise the desktop GitHub routes with local Git and an in-memory HTTP client."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from demo import fixture, git
from dotchat import github, webapp
from dotchat.store import StoreDB


class GitHubAPI(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = StoreDB(Path(folder.name) / "private")
        self.backend = webapp.ChatBackend(self.db)
        self.addCleanup(self.backend.shutdown)
        self.handler = webapp.make_handler(self.backend, lambda token: "")
        self.repo = self.db.home / "github" / "organizacion" / "demo"
        self.identity = {"repo": "organizacion/demo", "login": "cuenta"}

    def post(self, action, expected=200, *, authenticated=True, **body):
        raw = json.dumps(body).encode()
        token = self.backend.token if authenticated else "invalid"
        headers = (f"POST /api/github/{action} HTTP/1.0\r\nHost: 127.0.0.1\r\n"
                   f"X-DotChat-Token: {token}\r\nContent-Length: {len(raw)}\r\n\r\n").encode()
        result = bytearray()

        class Client:
            def makefile(self, *args):
                return io.BytesIO(headers + raw)

            def sendall(self, data):
                result.extend(data)

        self.handler(Client(), ("127.0.0.1", 1), None)
        head, payload = result.split(b"\r\n\r\n", 1)
        self.assertEqual(int(head.split()[1]), expected, payload[:300])
        return json.loads(payload)

    def clone(self):
        self.repo.mkdir(parents=True)
        fixture(self.repo)
        git(self.repo, "remote", "add", "origin", "https://github.com/organizacion/demo.git")
        objective = "Revisar la API y sus pruebas"
        with patch.object(github, "clone", return_value=self.repo) as clone:
            data = self.post("clone", objective=objective, **self.identity)
            clone.assert_called_once_with("organizacion/demo", self.db.home / "github", login="cuenta")
        active = data["active_room"]
        room = self.db.rooms[active["id"]]
        self.assertEqual(self.backend.active_room_id, room.id)
        self.assertEqual(Path(room.root), self.repo)
        self.assertEqual(active["name"], self.identity["repo"])
        self.assertEqual(active["github_repo"], self.identity["repo"])
        self.assertTrue(active["members"])
        self.assertTrue(active["team"])
        self.assertIn("api.py", [entry["path"] for entry in active["files"]])
        self.assertEqual(room.state()[1]["config"]["brief"]["objective"], objective)
        return room

    def test_session_required_and_writes_serialized_even_on_failure(self):
        with patch.object(self.backend, "github_request") as request:
            for action in ("status", "repos", "clone", "publish", "login", "team-push", "team-merge", "retry-merge"):
                self.post(action, 403, authenticated=False)
            request.assert_not_called()
        with patch.object(github, "clone", side_effect=ValueError("Sin conexión")) as clone:
            self.post("clone", 400, repo=self.identity["repo"])
            with self.backend.github_write:
                self.post("clone", 400, **self.identity)
                self.post("publish", 400, **self.identity)
            clone.assert_not_called()
            self.assertIn("Sin conexión", self.post("clone", 400, **self.identity)["error"])
            self.assertFalse(self.backend.github_write.locked())

    def test_interactive_login_is_explicit_and_cannot_open_twice(self):
        with patch.object(github, "start_login") as start:
            start.return_value.poll.return_value = None
            self.assertTrue(self.post("login")["ok"])
            self.post("login", 400)
            start.assert_called_once_with()

    def test_account_listing_and_project_are_separate(self):
        room = self.clone()
        identity = dict(installed=True, connected=True, login="cuenta", detail="")
        with patch.object(github, "account", return_value=dict(identity, connected=False, login="")) as account, \
             patch.object(github, "project", return_value=self.identity) as project:
            response = self.post("status", room_id=room.id)
            self.assertFalse(response["account"]["connected"])
            self.assertIsNone(response["project"])
            account.return_value = identity
            self.assertIsNone(self.post("status")["project"])
            project.assert_not_called()
            response = self.post("status", room_id=room.id)
            self.assertEqual(response["project"], self.identity)
            self.assertEqual(response["account"], identity)
            self.assertFalse(response["team_push"]["enabled"])
            project.assert_called_once_with(room.root)
            project.side_effect = ValueError("internal details")
            response = self.post("status", room_id=room.id)
            self.assertTrue(response["account"]["connected"])
            self.assertNotIn("internal details", response["project"]["detail"])
        page = {"repos": [self.identity], "page": 2, "has_more": False}
        with patch.object(github, "repositories", return_value=page) as repos:
            self.assertEqual(self.post("repos", query="demo", page=2), page)
            repos.assert_called_once_with("demo", 2)

    def test_team_push_grant_is_bound_to_account_and_shared_only_with_same_repo_rooms(self):
        room = self.clone()
        another_room = self.db.create_chat_for_project(self.repo, engine="dotkit", attach_starter_team=False)
        with patch.object(github, "project", return_value={**self.identity, "can_push": False}) as project:
            self.post("team-push", 400, room_id=room.id, enabled=True, **self.identity)
            project.return_value["can_push"] = True
            self.post("team-push", 400, room_id=room.id, enabled=True, **{**self.identity, "login": "otro"})
            self.assertEqual(self.post("team-push", room_id=room.id, enabled=True, **self.identity), {"enabled": True})
            grant = self.db.github_push_grant(another_room.d["common"])
            self.assertEqual({k: grant[k] for k in self.identity}, self.identity)
            self.assertIsNone(self.db.github_push_grant(str(self.repo.parent)))
            self.assertEqual(self.post("team-merge", room_id=another_room.id, enabled=True), {"merge": True})
            merged_grant = self.db.github_push_grant(room.d["common"])
            self.assertTrue(merged_grant["merge"])
            self.assertEqual(merged_grant["id"], grant["id"])
            self.post("retry-merge", 400, room_id=room.id, sha="b" * 40)
            project.side_effect = OSError("Fuera de línea")
            self.assertEqual(self.post("team-push", room_id=another_room.id, enabled=False), {"enabled": False})
            self.assertIsNone(self.db.github_push_grant(room.d["common"]))

    def test_delivery_worker_keeps_a_receipt_and_revocation_stops_queued_delivery(self):
        room = self.clone()
        sha = "a" * 40

        def push(_, *, authorized, **args):
            authorized()
            return dict(repo=args["repo"], branch=github.delivery_branch(args["sha"]))

        with patch.object(github, "publish_delivery", side_effect=push) as send:
            for allowed, revision in ((True, sha), (False, "b" * 40)):
                self.db.set_github_push_grant(room.d["common"], **self.identity)
                room.queue_github_delivery(sha=revision, base="c" * 40, target="main", task="CHAT-1", writers=["Iria"])
                if not allowed:
                    self.db.set_github_push_grant(room.d["common"])
                self.backend._push_reviewed_delivery(room)
                self.assertTrue(self.backend.github_write.acquire(timeout=5))
                self.backend.github_write.release()
                self.assertEqual(room.d["github_deliveries"], [])
                self.assertEqual(room.d["github_last_push"]["ok"], allowed)
                self.assertEqual(room.events()[-1]["github_delivery"]["sha"], revision)
            self.assertEqual(send.call_count, 2)

    def test_publish_requires_idle_room_and_exact_observed_version(self):
        room = self.clone()
        args = dict(self.identity, sha=git(self.repo, "rev-parse", "HEAD"), source_branch="main",
                    branch="dotchat/revision")
        result = {k: args[k] for k in ("repo", "branch", "sha")}
        with patch.object(github, "publish", return_value=result) as publish:
            self.post("publish", 400, room_id="unknown", **args)
            self.post("publish", 400, room_id=room.id, **dict(args, source_branch="other"))
            for key in ("job", "queue", "pending", "blocked", "work"):
                with self.subTest(key=key), patch.dict(room.d, {key: {"turn": "active"}}):
                    self.post("publish", 400, room_id=room.id, **args)
            with patch.object(room, "status", return_value=dict(room.status(), paused=True)):
                self.post("publish", 400, room_id=room.id, **args)
            publish.assert_not_called()
            self.assertEqual(self.post("publish", room_id=room.id, **args), result)
            publish.assert_called_once_with(room.root, **args)

        # Let the real publisher check identity, HEAD, origin and branch before transport.
        with patch.object(github, "_api", return_value={"login": "cuenta"}), \
             patch.object(github, "metadata", return_value=dict(repo=args["repo"], default_branch="main",
                                                               can_push=True)), \
             patch.object(github, "_transport") as transport:
            for change in ({"login": "otra"}, {"sha": "0" * 40}, {"repo": "otra/demo"}, {"branch": "main"}):
                with self.subTest(change=change):
                    self.post("publish", 400, room_id=room.id, **dict(args, **change))
            transport.assert_not_called()
