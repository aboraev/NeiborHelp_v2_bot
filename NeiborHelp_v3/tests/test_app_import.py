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


    def test_request_is_published_once_to_category_forum_topic(self):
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
                "bot.db.get_category_topic = lambda category, chat_id: 515 if category == 'repair' else None",
                "bot.db.save_publication_messages = lambda request_id, messages: None",
                "bot.db.update_group_message_id = lambda request_id, message_id: None",
                "bot.db.get_masters_for_category = lambda category: (_ for _ in ()).throw(AssertionError('must not DM subscribers'))",
                "bot.bot.send_message = lambda chat_id, text, **kwargs: (sent.append((chat_id, text, kwargs)) or SimpleNamespace(message_id=len(sent)))",
                "result = bot.deliver_request_to_category(7, {'category':'repair', 'subcategory':'plumbing', 'text':'Fix a tap', 'timing':'today', 'user_id':303})",
                "assert len(result) == 1",
                "assert result[0]['chat_id'] == bot.MASTERS_GROUP_ID == -1001234567890",
                "assert result[0]['thread_id'] == 515",
                "assert len(sent) == 1 and sent[0][0] == bot.MASTERS_GROUP_ID",
                "assert sent[0][2]['message_thread_id'] == 515",
                "assert 'Fix a tap' in sent[0][1] and 'Ремонт' in sent[0][1]",
                "assert sent[0][2]['reply_markup'].keyboard[0][0].callback_data == 'accept_7'",
                "assert bot.CATEGORIES['it']['sub'][-2:] == ['Умный дом', 'Видеонаблюдение']",
                "assert 'borrow' in bot.CATEGORIES and bot.CATEGORIES['borrow']['name'] == '🤝 Одолжить'",
            ])
            result = subprocess.run(
                [sys.executable, "-c", code], cwd=REPO, env=env,
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_forum_topics_keep_ids_rename_existing_and_add_borrow_category(self):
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
                "chat_id = bot.MASTERS_GROUP_ID",
                "bot.db.save_category_topic('repair', chat_id, 71)",
                "bot.bot.get_chat = lambda _: SimpleNamespace(is_forum=True)",
                "renamed = []",
                "general = []",
                "bot.bot.edit_general_forum_topic = lambda chat, name: general.append((chat, name))",
                "created = []",
                "bot.bot.edit_forum_topic = lambda chat, thread, **kw: renamed.append((chat, thread, kw['name']))",
                "bot.bot.create_forum_topic = lambda chat, name: (created.append((chat, name)) or SimpleNamespace(message_thread_id=900 + len(created)))",
                "bot.ensure_category_topics()",
                "assert renamed == [(chat_id, 71, bot.CATEGORIES['repair']['name'])]",
                "assert bot.db.get_category_topic('repair', chat_id) == 71",
                "assert general == [(chat_id, '📢 Информация')]",
                "assert len(created) == len(bot.CATEGORIES) - 1",
                "bot.ensure_category_topics()",
                "assert len(created) == len(bot.CATEGORIES) - 1",
                "assert (chat_id, '🤝 Одолжить') in created",
                "assert bot.db.get_category_topic('borrow', chat_id) is not None",
                "assert any(name == bot.CATEGORIES['it']['name'] for _, name in created)",
                "assert bot.CATEGORIES['it']['sub'][-2:] == ['Умный дом', 'Видеонаблюдение']",
            ])
            result = subprocess.run(
                [sys.executable, "-c", code], cwd=REPO, env=env,
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_admin_menu_is_scoped_and_description_back_keeps_draft(self):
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
                "assert all('admin' not in (button.callback_data or '') for row in bot.get_main_menu().keyboard for button in row)",
                "calls = []",
                "bot.bot.set_my_commands = lambda commands, **kwargs: calls.append((commands, kwargs))",
                "bot.bot.set_chat_menu_button = lambda **kwargs: None",
                "bot.configure_telegram_menu()",
                "assert 'admin' not in [cmd.command for cmd in calls[0][0]]",
                "assert any(cmd.command == 'admin' for cmd in calls[1][0])",
                "assert calls[1][1]['scope'].chat_id == bot.ADMIN_ID",
                "bot.user_states[77] = {'state':'waiting_for_timing','category':'it','subcategory':'Умный дом','text':'draft','timing':'today'}",
                "bot.bot.send_message = lambda *args, **kwargs: None",
                "bot.bot.answer_callback_query = lambda *args, **kwargs: None",
                "call = SimpleNamespace(from_user=SimpleNamespace(id=77), message=SimpleNamespace(chat=SimpleNamespace(id=77)), id='query')",
                "bot.back_to_text(call)",
                "assert bot.user_states[77] == {'state':'waiting_for_text','category':'it','subcategory':'Умный дом','text':'draft','timing':'today'}",
            ])
            result = subprocess.run(
                [sys.executable, "-c", code], cwd=REPO, env=env,
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_admin_menu_scope_and_acceptance_rejects_unsubscribed_master(self):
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
                "assert all('admin' not in (b.callback_data or '') for row in bot.get_main_menu().keyboard for b in row)",
                "shown = []",
                "bot.safe_edit = lambda call, text, *a, **kw: shown.append(text)",
                "bot.bot.answer_callback_query = lambda *a, **kw: None",
                "bot.show_info(SimpleNamespace(id='info', message=SimpleNamespace(chat=SimpleNamespace(id=444)), from_user=SimpleNamespace(id=444)))",
                "assert 'фото, видео или голосовые' in shown[-1].lower() and 'видны всем' in shown[-1].lower()",
                "bot.db.save_user(444, 'not_sub', 'master', ['tech'])",
                "rid = bot.db.save_request(999, 'customer', 'test', 'repair', 'small')",
                "answered = []",
                "bot.bot.answer_callback_query = lambda *a, **kw: answered.append((a, kw))",
                "call = SimpleNamespace(id='q', data='accept_'+str(rid), from_user=SimpleNamespace(id=444, username='not_sub', first_name='Worker'), message=SimpleNamespace(chat=SimpleNamespace(id=-1001234567890)))",
                "bot.accept_req(call)",
                "assert bot.db.get_request(rid)['status'] == 'new'",
                "assert answered and 'подписка' in answered[-1][0][1].lower()",
                "bot.db.save_user(445, 'sub', 'master', ['repair'])",
                "rid2 = bot.db.save_request(999, 'customer', 'test 2', 'repair', 'small')",
                "wrong_origin = SimpleNamespace(id='q2', data='accept_'+str(rid2), from_user=SimpleNamespace(id=445, username='sub', first_name='Worker'), message=SimpleNamespace(chat=SimpleNamespace(id=445)))",
                "bot.accept_req(wrong_origin)",
                "assert bot.db.get_request(rid2)['status'] == 'new'",
                "assert 'только в группе' in answered[-1][0][1].lower()",
                "sent = []",
                "bot.bot.send_message = lambda *a, **kw: sent.append((a, kw))",
                "bot.handle_unsolicited_text(SimpleNamespace(text='group chat', chat=SimpleNamespace(id=-1001234567890, type='supergroup'), from_user=SimpleNamespace(id=445)))",
                "assert not sent",
            ])
            result = subprocess.run(
                [sys.executable, "-c", code], cwd=REPO, env=env,
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unauthorized_media_is_not_stored_or_forwarded(self):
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
                "bot.bot.send_message = lambda chat_id, text, **kwargs: sent.append((chat_id, text))",
                "bot.user_states[55] = {'state':'waiting_for_text','category':'repair'}",
                "bot.ignore_unrequested_media(SimpleNamespace(content_type='voice', from_user=SimpleNamespace(id=55), chat=SimpleNamespace(id=55, type='private')))",
                "assert bot.user_states[55]['state'] == 'waiting_for_text' and not sent",
                "bot.ignore_unrequested_media(SimpleNamespace(content_type='photo', from_user=SimpleNamespace(id=55), chat=SimpleNamespace(id=55, type='private')))",
                "assert bot.user_states[55]['state'] == 'waiting_for_text' and sent",
                "assert 'только текст' in sent[-1][1]",
            ])
            result = subprocess.run(
                [sys.executable, "-c", code], cwd=REPO, env=env,
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)



    def test_catalog_admin_and_user_menus(self):
        with tempfile.TemporaryDirectory() as temp:
            env = dict(os.environ, HOME=temp, NEIGHBORS_BOT_DB=str(Path(temp) / 'test.db'),
                       BOT_TOKEN='123456:IMPORT_ONLY_TEST_TOKEN', MASTERS_GROUP_ID='-1001234567890',
                       ADMIN_ID='123456789', PYTHONPATH=str(REPO))
            code = """
from types import SimpleNamespace as N
import bot as app
admin = app.ADMIN_ID
assert app.BECOME_MASTER_BUTTON == '🙋 Готов помочь'
assert app.get_master_settings_menu(None).keyboard[0][0].text == app.BECOME_MASTER_BUTTON
assert app.topic_unchanged(N(description='Bad Request: TOPIC_NOT_MODIFIED'))
assert not app.topic_unchanged(N(description='Bad Request: TOPIC_CLOSED'))
sent, edited, answers = [], [], []
app.bot.send_message = lambda chat, text, **kw: sent.append((text, kw.get('reply_markup')))
app.bot.answer_callback_query = lambda *a, **kw: answers.append(a)
app.safe_edit = lambda call, text, markup=None: edited.append((text, markup))
def event(uid, data='', text='', private=True):
    chat = N(id=uid, type='private' if private else 'supergroup')
    return N(id='call', data=data, text=text, chat=chat, message=N(chat=chat), from_user=N(id=uid))
def click(data, uid=admin, **kw):
    app.admin_catalog(event(uid, data, **kw))
def confirm():
    return next(b.callback_data for row in sent[-1][1].keyboard for b in row if b.text == 'Подтвердить')
def buttons(markup):
    return [b.callback_data for row in markup.keyboard for b in row]
click('catalog:new:-', 55)
click('catalog:new:-', private=False)
assert not app.user_states
click('catalog:new:-')
app.admin_catalog_text(event(admin, text='Сад\\n' + 'я' * 60))
token = confirm()
click(token, 55)
assert len(app.CATEGORIES) == 9
click(token)
click(token)
key = next(k for k in app.CATEGORIES if k.startswith('c') and len(k) == 20)
assert app.CATEGORIES[key]['sub'] == ['я' * 60] and len(app.CATEGORIES) == 10
assert not app.CATEGORIES[key]['enabled']
app.need_help(event(55))
assert 'cat_' + key not in buttons(edited[-1][1])
app.pick_cat(event(55, 'cat_' + key))
assert app.user_states[55]['state'] == 'waiting_for_category'
created, group_posts = [], []
def create(*args):
    created.append(args)
    if len(created) == 1:
        raise RuntimeError('Telegram unavailable')
    return N(message_thread_id=301)
def send(chat, text, **kw):
    if chat == app.MASTERS_GROUP_ID:
        assert 'message_thread_id' not in kw
        group_posts.append(text)
        if len(group_posts) == 1:
            raise RuntimeError('Cannot write in General')
    else:
        sent.append((text, kw.get('reply_markup')))
app.bot.create_forum_topic = create
app.bot.send_message = send
click('catalog:open:' + key)
opening = confirm()
click(opening)
assert not app.CATEGORIES[key]['enabled'] and not group_posts
click(opening)
assert app.CATEGORIES[key]['enabled'] and not app.CATEGORIES[key]['draft']
assert len(created) == 2 and len(app.catalog_announcements(key)) == 1
click('catalog:retry:' + key)
assert not app.catalog_announcements(key) and len(created) == 2
assert group_posts[0] == group_posts[1]
assert 'я' * 60 in group_posts[1]
assert all(label in group_posts[1] for label in (app.MAIN_MENU_BUTTON, app.HELP_BUTTON,
           app.EDIT_CATS_BUTTON, app.FINISH_CATS_BUTTON, app.BECOME_MASTER_BUTTON))
click('catalog:retry:' + key)
assert len(group_posts) == 2
click('catalog:subs:' + key)
app.admin_catalog_text(event(admin, text='я' * 60 + chr(10) + 'Полив'))
click(confirm())
assert 'Полив' in group_posts[-1] and 'ничего менять не нужно' in group_posts[-1]
assert app.FINISH_CATS_BUTTON not in group_posts[-1]
app.need_help(event(55))
assert 'cat_' + key in buttons(edited[-1][1])
app.pick_cat(event(55, 'cat_' + key))
sub = next(b for b in buttons(edited[-1][1]) if b.startswith('sub_'))
assert len(sub.encode()) <= 64
app.pick_sub(event(55, sub))
assert app.user_states[55]['subcategory'] == 'я' * 60
click('catalog:disable:' + key)
click(confirm())
assert not app.CATEGORIES[key]['enabled']
assert app.db.get_category_topic(key, app.MASTERS_GROUP_ID) == 301
"""
            result = subprocess.run([sys.executable, '-c', code], cwd=REPO, env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
