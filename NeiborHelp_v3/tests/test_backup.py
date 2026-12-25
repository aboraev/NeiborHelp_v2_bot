import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path

from backup import create_backup, create_weekly_backup_if_due


class BackupTests(unittest.TestCase):
    def test_backup_contains_consistent_db_and_excludes_env(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            (root / "bot.py").write_text("print('ok')", encoding="utf-8")
            (root / ".env").write_text("BOT_TOKEN=secret", encoding="utf-8")
            db = Path(temp) / "neighbors_bot.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE requests (id INTEGER PRIMARY KEY, text TEXT)")
            con.execute("INSERT INTO requests(text) VALUES ('request')")
            con.commit()
            con.close()
            out = Path(temp) / "backups"
            archive = create_backup(root, db, out, label="test")
            self.assertTrue(archive.is_file())
            with tarfile.open(archive, "r:gz") as tar:
                names = tar.getnames()
                self.assertIn("project/bot.py", names)
                self.assertIn("data/neighbors_bot.db", names)
                self.assertIn("MANIFEST.json", names)
                self.assertNotIn("project/.env", names)
                extracted = tar.extractfile("data/neighbors_bot.db")
                data = extracted.read()
            restored = Path(temp) / "restored.db"
            restored.write_bytes(data)
            check = sqlite3.connect(restored)
            self.assertEqual(check.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(check.execute("SELECT COUNT(*) FROM requests").fetchone()[0], 1)
            check.close()

    def test_weekly_backup_due_once_and_then_suppressed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            (root / "bot.py").write_text("pass\n", encoding="utf-8")
            db = Path(temp) / "db.sqlite"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE t (n INTEGER)")
            con.commit()
            con.close()
            out = Path(temp) / "backups"
            first = create_weekly_backup_if_due(root, db, out)
            self.assertIsNotNone(first)
            second = create_weekly_backup_if_due(root, db, out)
            self.assertIsNone(second)


if __name__ == "__main__":
    unittest.main()
