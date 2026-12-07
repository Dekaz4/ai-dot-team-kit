"""Exercise the local launcher and the same HTTP handlers as the desktop window."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from demo import fixture
from dotchat import ui, webapp
from dotchat.store import StoreDB
from dotkit.cli import dispatch


class CoordinatorSettings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def test_launcher_enables_delegation_once_and_respects_revocation(self):
        seen = []
        def window(db, **kwargs):
            seen.append(db.get_prefs()["delegated"])
            if seen[-1]:
                db.set_prefs(delegated=False)
            db.close()

        args = ["--data", str(self.home / "private"), "--no-browser"]
        with patch.object(webapp, "serve_desktop", side_effect=window):
            for flags in ([], ["--delegate"], ["--delegate"]):
                self.assertEqual(ui.main(args + flags), 0)
        self.assertEqual(seen, [None, True, False])

    def test_search_and_team_setup_on_the_desktop_endpoints(self):
        repo = self.home / "repo"
        repo.mkdir()
        request = fixture(repo)
        request.pop("task")
        dispatch(repo, "adopt", request)
        db = StoreDB(self.home / "private")
        backend = webapp.ChatBackend(db)
        self.addCleanup(backend.shutdown)
        room = db.register(repo)
        handler = webapp.make_handler(backend, lambda token: "")

        def post(path, **data):
            body = json.dumps(dict(room_id=room.id, **data)).encode()
            headers = (f"POST /api/{path} HTTP/1.0\r\nHost: 127.0.0.1\r\nX-DotChat-Token: {backend.token}\r\n"
                       f"Content-Length: {len(body)}\r\n\r\n").encode()
            result = bytearray()
            class Client:
                def makefile(self, *args):
                    return io.BytesIO(headers + body)

                def sendall(self, data):
                    result.extend(data)
            handler(Client(), ("127.0.0.1", 1), None)
            head, payload = result.split(b"\r\n\r\n", 1)
            self.assertIn(b"200 OK", head, payload)
            return json.loads(payload)

        self.assertTrue(post("prefs", auto_work=True, delegated=True)["prefs"]["delegated"])
        team = post("work/team", expected_state=room.status()["state_commit"])
        self.assertTrue(team["room"]["automation"]["delegated"])
        self.assertGreater(team["room"]["agent_setup"]["total"], 0)
        self.assertTrue(team["roster"])
        for p in team["room"]["team"]:
            self.assertEqual(p["role_name"], team["catalog_profiles"][p["profile"]])
        with patch.object(backend.sv, "send") as send:
            post("consult", mode="search")
            send.assert_called_with(room, "Busca mejoras")
            post("consult", mode="inspect")
            send.assert_called_with(room, "Revisa el código")
