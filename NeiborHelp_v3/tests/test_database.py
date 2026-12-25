import sqlite3
import tempfile
import unittest
from pathlib import Path

import database


class DatabaseSmokeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        database.DB_NAME = str(Path(self.temp.name) / "test.db")
        database.init_db()
        self.db = database.Database()

    def tearDown(self):
        self.temp.cleanup()

    def test_category_catalog_seed_is_repeatable_and_preserves_edits(self):
        defaults = {'repair': {'name': 'Ремонт', 'sub': ['Сантехника']},
                    'it': {'name': 'IT', 'sub': ['Сайты']}}
        first = database.seed_and_load_categories(defaults)
        self.assertEqual(first['repair']['sub'], ['Сантехника'])
        with sqlite3.connect(database.DB_NAME) as conn:
            conn.execute("UPDATE category_catalog SET name=?, enabled=0 WHERE category_key='repair'", ('Новое имя',))
        second = database.seed_and_load_categories(defaults)
        self.assertEqual(second['repair']['name'], 'Новое имя')
        self.assertFalse(second['repair']['enabled'])
        self.assertEqual(list(second), ['repair', 'it'])

    def test_category_seed_does_not_delete_existing_data(self):
        self.db.save_user(42, 'admin', 'master', ['repair'])
        self.db.save_category_topic('repair', -100123, 123)
        rid = self.db.save_request(42, 'admin', 'test', 'repair', 'Сантехника')
        database.seed_and_load_categories({'repair': {'name': 'Ремонт', 'sub': ['Сантехника']}})
        self.assertEqual(self.db.get_user(42)['categories'], ['repair'])
        self.assertEqual(self.db.get_category_topic('repair', -100123), 123)
        self.assertIsNotNone(self.db.get_request(rid))

    def test_catalog_update_validation_and_atomicity(self):
        database.seed_and_load_categories({'it': {'name': 'IT', 'sub': ['Сайты']}})
        database.update_catalog_category('it', name=' Информатика ', subcategories=['Боты', 'Сети'], enabled=False)
        result = database.seed_and_load_categories({})['it']
        self.assertEqual((result['name'], result['sub'], result['enabled']),
                         ('Информатика', ['Боты', 'Сети'], False))
        with self.assertRaises(ValueError):
            database.update_catalog_category('it', name='Ошибочное', subcategories=['Боты', 'БОТЫ'])
        self.assertEqual(database.seed_and_load_categories({})['it']['name'], 'Информатика')
        with self.assertRaises(ValueError):
            database.update_catalog_category('missing', name='Нет')

    def test_create_catalog_draft_and_reject_duplicates(self):
        database.create_catalog_category('garden1', ' Сад ', ['Посадка', 'Полив'])
        row = database.seed_and_load_categories({})['garden1']
        self.assertEqual((row['name'], row['sub'], row['enabled']), ('Сад', ['Посадка', 'Полив'], False))
        with self.assertRaises(sqlite3.IntegrityError):
            database.create_catalog_category('garden1', 'Другой', [])
        with self.assertRaises(ValueError):
            database.create_catalog_category('bad_key', 'Имя', [])
        with self.assertRaises(ValueError):
            database.create_catalog_category('other1', 'Имя', ['Сад', 'сад'])
        self.assertNotIn('other1', database.seed_and_load_categories({}))

    def test_refusal_is_atomic_and_reason_persists(self):
        db = self
        rid = db.db.save_request(55, 'client', 'test', 'repair', 'test')
        db.db.update_request_status(rid, 'accepted', 88, 'master')
        self.assertFalse(db.db.reopen_after_master_refusal(rid, 99, 'wrong'))
        self.assertTrue(db.db.reopen_after_master_refusal(rid, 88, 'Нет времени'))
        row = db.db.get_request(rid)
        self.assertEqual(row['status'], 'new')
        self.assertIsNone(row['master_id'])
        self.assertEqual(row['last_refusal_reason'], 'Нет времени')
        self.assertFalse(db.db.reopen_after_master_refusal(rid, 88, 'again'))

    def test_status_changes_keep_master(self):
        rid = self.db.save_request(55, 'client', 'test', 'repair', 'test')
        self.db.update_request_status(rid, 'accepted', 88, 'master')
        self.db.update_request_status(rid, 'in_progress')
        row = self.db.get_request(rid)
        self.assertEqual((row['status'], row['master_id'], row['master_username']),
                         ('in_progress', 88, 'master'))
        self.db.update_request_status(rid, 'done')
        row = self.db.get_request(rid)
        self.assertEqual((row['status'], row['master_id']), ('done', 88))

    def test_user_request_admin_and_rating_operations(self):
        self.db.save_user(101, "neighbor", "master", ["repair"])
        self.db.save_user(202, "resident", "customer", [])
        self.assertEqual(self.db.get_user(101)["categories"], ["repair"])
        self.db.update_rating(101, 5)
        self.assertEqual(self.db.get_user(101)["rating_count"], 1)

        request_id = self.db.save_request(
            202, "resident", "Help with a shelf", "repair", "small", "today", "@resident"
        )
        self.db.update_group_message_id(request_id, 909)
        self.db.add_edit_history(request_id, "Updated task", "2025-01-01 12:00:00")
        self.assertEqual(self.db.get_request(request_id)["group_message_id"], 909)
        self.db.update_request_status(request_id, "accepted", 101, "neighbor")
        self.assertEqual(self.db.get_request(request_id)["master_id"], 101)
        self.assertEqual(len(self.db.get_requests_by_user(202)), 1)
        self.assertEqual(len(self.db.get_requests_by_master(101)), 1)

        self.db.ban_user(202)
        self.assertNotIn(202, self.db.get_user_ids_by_role())
        self.db.unban_user(202)
        self.assertIn(202, self.db.get_user_ids_by_role())
        stats = self.db.get_stats()
        self.assertEqual(stats["total_users"], 2)
        self.assertEqual(stats["req_total"], 1)

    def test_category_routing_and_atomic_authorized_acceptance(self):
        self.db.save_user(101, "repair_master", "master", ["repair"])
        self.db.save_user(102, "tech_master", "master", ["tech"])
        self.db.save_user(103, "multi_master", "master", ["repair", "tech"])
        self.db.save_user(104, "banned_master", "master", ["repair"])
        self.db.ban_user(104)
        self.db.save_user(202, "resident", "customer", [])

        self.assertEqual(set(self.db.get_masters_for_category("repair")), {101, 103})
        self.assertEqual(set(self.db.get_masters_for_category("tech")), {102, 103})
        self.assertEqual(self.db.get_masters_for_category("unknown"), [])

        request_id = self.db.save_request(202, "resident", "Fix a tap", "repair", "plumbing")
        self.assertFalse(self.db.accept_request_for_master(request_id, 102, "tech_master"))
        self.assertFalse(self.db.accept_request_for_master(request_id, 202, "resident"))
        self.assertFalse(self.db.accept_request_for_master(request_id, 104, "banned_master"))
        self.assertTrue(self.db.accept_request_for_master(request_id, 101, "repair_master"))
        self.assertFalse(self.db.accept_request_for_master(request_id, 103, "multi_master"))
        request = self.db.get_request(request_id)
        self.assertEqual(request["status"], "accepted")
        self.assertEqual(request["master_id"], 101)

        # A subscribed master may test the customer flow from the same Telegram account.
        self.db.save_user(303, "self_master", "master", ["repair"])
        self_request = self.db.save_request(303, "self_master", "Own test", "repair", "small")
        self.assertTrue(self.db.accept_request_for_master(self_request, 303, "self_master"))

        deliveries = [{"chat_id": 101, "message_id": 55}, {"chat_id": 103, "message_id": 56}]
        self.db.save_publication_messages(request_id, deliveries)
        self.assertEqual(self.db.get_publication_messages(request_id), deliveries)

    def test_archive_and_clear_requests_preserve_users_and_autoincrement(self):
        self.db.save_user(501, "worker", "master", ["repair"])
        first = self.db.save_request(900, "test", "test request", "repair", "small")
        second = self.db.save_request(901, "test2", "second", "tech", "computers")
        self.db.save_category_topic("repair", -100123, 777)
        self.assertEqual(self.db.get_category_topic("repair", -100123), 777)
        self.assertEqual(self.db.archive_active_requests(), 2)
        self.assertEqual(self.db.get_request(first)["status"], "archived")
        self.assertEqual(self.db.get_stats()["req_total"], 2)
        self.db.delete_all_requests()
        self.assertEqual(self.db.get_stats()["req_total"], 0)
        self.assertEqual(self.db.get_user(501)["role"], "master")
        next_id = self.db.save_request(902, "test3", "third", "repair", "small")
        self.assertGreater(next_id, second)

    def test_legacy_schema_is_migrated_without_dropping_data(self):
        conn = sqlite3.connect(database.DB_NAME)
        conn.executescript("""
            DROP TABLE users;
            DROP TABLE requests;
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER UNIQUE,
                username TEXT, role TEXT DEFAULT 'customer', categories TEXT,
                rating REAL DEFAULT 0.0, rating_count INTEGER DEFAULT 0,
                is_verified INTEGER DEFAULT 0
            );
            CREATE TABLE requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, username TEXT,
                text TEXT, category TEXT, subcategory TEXT, status TEXT DEFAULT 'new',
                master_id INTEGER, master_username TEXT, timing TEXT, contact TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO users(user_id, username, role, categories) VALUES (303, 'legacy', 'master', '["repair"]');
            INSERT INTO requests(user_id, username, text, category, subcategory) VALUES (303, 'legacy', 'old request', 'repair', 'small');
        """)
        conn.commit()
        conn.close()

        database.init_db()
        migrated = database.Database()
        self.assertEqual(migrated.get_user(303)["username"], "legacy")
        self.assertEqual(migrated.get_request(1)["text"], "old request")
        migrated.ban_user(303)
        self.assertEqual(migrated.get_stats()["banned"], 1)
        migrated.update_group_message_id(1, 44)
        self.assertEqual(migrated.get_request(1)["group_message_id"], 44)
        migrated.save_publication_messages(1, [{"chat_id": 303, "message_id": 77}])
        self.assertEqual(migrated.get_publication_messages(1), [{"chat_id": 303, "message_id": 77}])


if __name__ == "__main__":
    unittest.main()
