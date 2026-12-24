import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]


class BotImportSmokeTest(unittest.TestCase):
    def test_handlers_register_without_starting_polling(self):
        with tempfile.TemporaryDirectory() as temp:
            env = os.environ.copy()
            env.update({
                "HOME": temp,
                "NEIGHBORS_BOT_DB": str(Path(temp) / "test.db"),
                "BOT_TOKEN": "123456:IMPORT_ONLY_TEST_TOKEN",
                "MASTERS_GROUP_ID": "-1001234567890",
                "ADMIN_ID": "123456789",
                "GROUP_INVITE_LINK": "https://t.me/example",
                "PYTHONPATH": str(REPO),
            })
            result = subprocess.run(
                [sys.executable, "-c",
                 "import bot; assert len(bot.bot.message_handlers) >= 1; "
                 "assert len(bot.bot.callback_query_handlers) >= 1; "
                 "assert bot.db.get_stats()['total_users'] == 0"],
                cwd=REPO, env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("Бот запущен", result.stdout)


    def test_request_delivery_is_private_and_category_filtered(self):
        with tempfile.TemporaryDirectory() as temp:
            env = os.environ.copy()
            env.update({
                "HOME": temp,
                "NEIGHBORS_BOT_DB": str(Path(temp) / "test.db"),
                "BOT_TOKEN": "123456:IMPORT_ONLY_TEST_TOKEN",
                "MASTERS_GROUP_ID": "-1001234567890",
                "ADMIN_ID": "123456789",
                "PYTHONPATH": str(REPO),
            })
            code = "\n".join([
                "import bot",
                "from types import SimpleNamespace",
                "sent = []",
                "bot.db.get_masters_for_category = lambda category: [101, 303] if category == 'repair' else [202]",
                "bot.db.save_publication_messages = lambda request_id, messages: None",
                "bot.db.get_request = lambda request_id: {'status': 'new'}",
                "bot.bot.send_message = lambda chat_id, text, reply_markup=None: (sent.append((chat_id, text, reply_markup)) or SimpleNamespace(message_id=len(sent)))",
                "result = bot.deliver_request_to_category(7, {'category':'repair', 'subcategory':'plumbing', 'text':'Fix a tap', 'timing':'today', 'user_id':303})",
                "assert [row['chat_id'] for row in result] == [101]",
                "assert [row[0] for row in sent] == [101]",
                "assert all('Fix a tap' in row[1] and 'Контакт заказчика' in row[1] for row in sent)",
                "assert bot.MASTERS_GROUP_ID not in [row[0] for row in sent]",
                "assert bot.MAIN_MENU_BUTTON == '🏠 Главное меню'",
                "assert any('menu' in handler.get('filters', {}).get('commands', []) for handler in bot.bot.message_handlers)",
            ])
            result = subprocess.run(
                [sys.executable, "-c", code], cwd=REPO, env=env,
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
