import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing

from dotchat.backup import create_backup, restore_backup
from dotchat.store import StoreDB
from tests.test_paperclip_hermes import _init_git_repo


class BackupRecovery(unittest.TestCase):
    def test_restore_separate_directory_preserves_history_and_pending_receipt(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            repo = root / "repo"
            sha = _init_git_repo(repo)
            home = root / "original"
            db = StoreDB(home)
            try:
                room = db.register_or_adopt(repo, attach_starter_team=True)
                room.event("Revisión", "Prueba de comportamiento", evidence={"sha": sha, "passed": True})
                room.d["paperclip"]["turn_receipt"] = {"run_id": "pending", "response": {"text": "resultado"}}
                room.save()
                with db.db:
                    db.db.execute("insert into memories values (?, ?, ?, ?, ?)",
                                  (room.id, "review", "private", json.dumps({"sha": sha}), 1))
                backup = create_backup(home, output_dir=root / "copies")
                restored = restore_backup(backup["archive"], root / "restored")
                self.assertEqual(restored["integrity"], "ok")
                with closing(sqlite3.connect(root / "restored/chat.sqlite")) as copy:
                    for table in ("rooms", "events", "roster", "settings", "memories"):
                        query = f"select * from {table} order by rowid"
                        self.assertEqual(copy.execute(query).fetchall(), db.db.execute(query).fetchall())
            finally:
                db.close()
