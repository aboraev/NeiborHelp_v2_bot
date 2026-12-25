from instance_guard import acquire_bot_lock
acquire_bot_lock()
import json, os, random, uuid, telebot
from threading import RLock
from telebot import types
from dotenv import load_dotenv
load_dotenv(os.path.expanduser('~/.env'))
from database import (Database, seed_and_load_categories, create_catalog_category,
                      update_catalog_category, catalog_announcements,
                      mark_catalog_announcement_sent)
BOT_TOKEN = os.getenv('BOT_TOKEN')
MASTERS_GROUP_ID = int(os.getenv('MASTERS_GROUP_ID'))
ADMIN_ID = int(os.getenv('ADMIN_ID'))
if not BOT_TOKEN or not MASTERS_GROUP_ID or not ADMIN_ID:
    print('Ошибка: проверьте .env!'); exit()

bot = telebot.TeleBot(BOT_TOKEN)
db = Database()

CATEGORIES = {
    'repair': {'name': '🔧 Ремонт', 'sub': ['Сантехника', 'Электрика', 'Плитка', 'Малярка', 'Сборка мебели', 'Мелкий ремонт']},
    'tech': {'name': '💻 Техника', 'sub': ['Компьютеры', 'Телефоны', 'Бытовая техника', 'ТВ/Аудио', 'Настройка ПО']},
    'auto': {'name': '🚗 Авто', 'sub': ['Помощь с авто', 'Перевозки', 'Погрузка', 'Прикуривание', 'Совместные поездки']},
    'consult': {'name': '📚 Консультации', 'sub': ['Юрист', 'Бухгалтер', 'Риэлтор', 'Психолог']},
    'it': {'name': '💡 IT', 'sub': ['Сайты', 'Боты', 'Настройка ПК', 'Wi-Fi/сети', 'Умный дом', 'Видеонаблюдение']},
    'kids': {'name': '👶 Дети', 'sub': ['Няня', 'Тренер', 'Репетитор']},
    'flora': {'name': '🌿 Растения/Животные', 'sub': ['Выгул', 'Передержка', 'Груминг', 'Полив', 'Уход за садом']},
    'borrow': {'name': '🤝 Одолжить', 'sub': ['Инструменты', 'Бытовые вещи', 'Детские вещи', 'Другое']},
    'other': {'name': '❓ Другое', 'sub': ['Разное']}
}
# Existing keys remain stable so saved subscriptions and forum topics continue to work.
CATEGORIES = seed_and_load_categories(CATEGORIES)
def request_post_text(request_id, request, status='new'):
    category = request.get('category')
    cat_name = CATEGORIES.get(category, {}).get('name', category or 'Без категории')
    heading = {
        'new': '🆕 НОВАЯ ЗАЯВКА',
        'accepted': '✅ ЗАЯВКА ПРИНЯТА',
        'in_progress': '⚙️ ЗАЯВКА В РАБОТЕ',
        'done': '✔️ ЗАЯВКА ВЫПОЛНЕНА',
        'cancelled': '❌ ЗАЯВКА ОТМЕНЕНА',
        'archived': '📦 ЗАЯВКА В АРХИВЕ',
    }.get(status, '📋 ЗАЯВКА')
    text = (f'{heading} №{request_id}\n📂 {cat_name} · {request.get("subcategory") or ""}'
            f'\n⏰ {request.get("timing") or "Не указано"}\n📝 {request.get("text") or ""}')
    if status == 'new' and request.get('last_refusal_reason'):
        text += '\n\n🔄 Предыдущий исполнитель отказался. Причина: ' + request['last_refusal_reason']
    if status == 'accepted':
        text += f'\n\nИсполнитель: {request.get("master_username") or request.get("master_id") or "не указан"}'
    elif status == 'new':
        text += '\n\nПервый подходящий подписчик может принять заявку. Контакт заказчика будет доступен после принятия.'
    return text


def request_post_markup(request_id, status='new'):
    markup = types.InlineKeyboardMarkup(row_width=1)
    if status == 'new':
        markup.add(types.InlineKeyboardButton('✅ Принять заявку', callback_data='accept_' + str(request_id)))
    return markup


def topic_bindings():
    bindings = json.loads(os.getenv('MASTERS_TOPIC_IDS', '{}'))
    if not isinstance(bindings, dict) or any(
        key not in CATEGORIES or type(value) is not int or value < 2
        for key, value in bindings.items()
    ) or len(set(bindings.values())) != len(bindings):
        raise ValueError('MASTERS_TOPIC_IDS: нужны уникальные ID тем по ключам категорий')
    return bindings


def ensure_category_topics():
    """Use the built-in general topic for information; never delete any topic."""
    try:
        bindings = topic_bindings()
        chat = bot.get_chat(MASTERS_GROUP_ID)
    except Exception as exc:
        print(f'Не удалось проверить настройки форума: {type(exc).__name__}', flush=True)
        return
    if not getattr(chat, 'is_forum', False):
        print('Включите «Темы» в настройках группы мастеров.', flush=True)
        return
    # Detect collisions with already saved category mappings before writing anything.
    current = {key: db.get_category_topic(key, MASTERS_GROUP_ID) for key in CATEGORIES}
    desired = {**current, **bindings}
    known = [value for value in desired.values() if value is not None]
    if len(known) != len(set(known)) or 1 in known:
        print('Повторяющиеся или недопустимые ID тем категорий; настройка пропущена.', flush=True)
        return
    try:
        bot.edit_general_forum_topic(MASTERS_GROUP_ID, '📢 Информация')
    except Exception as exc:
        log_topic_error('общая тема', exc)
    for key, category in CATEGORIES.items():
        name = category['name'][:128]
        thread_id = desired[key]
        if not category['enabled'] and not thread_id:
            continue  # Draft topics are created only upon publication.
        try:
            if thread_id:
                try:
                    bot.edit_forum_topic(MASTERS_GROUP_ID, thread_id, name=name)
                except Exception as exc:
                    if not topic_unchanged(exc):
                        raise
            else:
                thread_id = bot.create_forum_topic(MASTERS_GROUP_ID, name).message_thread_id
            if thread_id != current[key]:
                db.save_category_topic(key, MASTERS_GROUP_ID, thread_id)
        except Exception as exc:
            log_topic_error(key, exc)


def topic_unchanged(exc):
    return 'not modified' in str(getattr(exc, 'description', '')).lower().replace('_', ' ')


def log_topic_error(key, exc):
    if not topic_unchanged(exc):
        detail = str(getattr(exc, 'description', '') or type(exc).__name__)
        token = os.getenv('BOT_TOKEN', '')
        if token:
            detail = detail.replace(token, '[скрыто]')
        print(f'Не удалось настроить тему {key}: {detail[:200]}. Проверьте ID и право «Управление темами».', flush=True)


def deliver_request_to_category(request_id, request, notice=None):
    """Publish one canonical post in the masters group, not one DM per subscriber."""
    status = request.get('status', 'new')
    text = request_post_text(request_id, request, status=status)
    if notice:
        text = str(notice) + '\n' + text
    thread_id = db.get_category_topic(request.get('category'), MASTERS_GROUP_ID)
    if not thread_id:
        print(f'Нет темы для заявки {request_id}; публикация пропущена.', flush=True)
        return []
    kwargs = {'reply_markup': request_post_markup(request_id, status), 'message_thread_id': thread_id}
    try:
        sent = bot.send_message(MASTERS_GROUP_ID, text, **kwargs)
    except Exception as exc:
        print(f'Публикация в группе не удалась: request={request_id}, group={MASTERS_GROUP_ID}, error={type(exc).__name__}', flush=True)
        return []
    delivery = {'chat_id': MASTERS_GROUP_ID, 'message_id': sent.message_id}
    if thread_id:
        delivery['thread_id'] = thread_id
    db.save_publication_messages(request_id, [delivery])
    db.update_group_message_id(request_id, sent.message_id)
    return [delivery]

def close_published_request_copies(request_id, text, reply_markup=None):
    deliveries = db.get_publication_messages(request_id)
    if not deliveries:
        request = db.get_request(request_id)
        if request and request.get('group_message_id'):
            deliveries = [{'chat_id': MASTERS_GROUP_ID, 'message_id': request['group_message_id']}]
    for delivery in deliveries:
        try:
            bot.edit_message_text(text, delivery['chat_id'], delivery['message_id'], reply_markup=reply_markup)
        except Exception as exc:
            print(f'Could not update request copy {delivery}: {exc}')


STATUS_EMOJI = {'new': '🆕', 'accepted': '✅', 'in_progress': '⚙️', 'done': '✔️', 'cancelled': '❌', 'archived': '📦'}
SPAM_WORDS = ['заработок', 'крипто', 'инвестиции', 'казино', 'бесплатно', 'акция']
captcha_answers = {}
user_states = {}
MAIN_MENU_BUTTON = '🏠 Главное меню'
HELP_BUTTON = '🛠️ Я могу помочь'
EDIT_CATS_BUTTON = '⚙️ Изменить категории'
BECOME_MASTER_BUTTON = '🙋 Готов помочь'
FINISH_CATS_BUTTON = '✔️ Готово'

def safe_edit(call, text, markup=None):
    if not text or not text.strip():
        text = '🏠 Меню'
    try:
        bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup)
    except Exception as e:
        err_msg = str(e)
        if 'not modified' in err_msg:
            pass
        elif 'text must be non-empty' in err_msg:
            print(f'Empty text error: text={repr(text)}')
        else:
            print('Edit err:', e)
def get_home_keyboard():
    keyboard = types.ReplyKeyboardMarkup(resize_keyboard=True, is_persistent=True, one_time_keyboard=False)
    keyboard.row(types.KeyboardButton(MAIN_MENU_BUTTON))
    return keyboard


def send_home_screen(chat_id, greeting='Выберите, что нужно сделать:'):
    # Persistent reply-keyboard shortcut remains visible while inline screens change.
    bot.send_message(chat_id, 'Кнопка «🏠 Главное меню» всегда доступна внизу экрана.',
                     reply_markup=get_home_keyboard())
    bot.send_message(chat_id, greeting, reply_markup=get_main_menu())


def get_main_menu():
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('🆘 Мне нужна помощь', callback_data='need_help'))
    m.add(types.InlineKeyboardButton(HELP_BUTTON, callback_data='master_settings'))
    m.add(types.InlineKeyboardButton('📋 Мои заявки', callback_data='my_requests_menu'))
    m.add(types.InlineKeyboardButton('ℹ️ Инфо', callback_data='info'))
    return m

def get_master_settings_menu(user):
    m = types.InlineKeyboardMarkup(row_width=1)
    if user and user['role'] == 'master':
        m.add(types.InlineKeyboardButton(EDIT_CATS_BUTTON, callback_data='edit_cats'))
        m.add(types.InlineKeyboardButton('🚫 Отписаться от мастеров', callback_data='unsubscribe_master'))
    else:
        m.add(types.InlineKeyboardButton(BECOME_MASTER_BUTTON, callback_data='edit_cats'))
    m.add(types.InlineKeyboardButton('🆘 Мне нужна помощь', callback_data='need_help'))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='home'))
    return m

@bot.message_handler(commands=['start'], chat_types=['private'])
def cmd_start(message):
    user = db.get_user(message.from_user.id)
    if user and user.get('is_verified'):
        send_home_screen(message.chat.id, 'С возвращением! Выберите, что нужно сделать:')
        return
    a, b = random.randint(1, 10), random.randint(1, 10)
    correct = a + b
    opts = sorted([correct - 1, correct, correct + 1], key=lambda x: random.random())
    captcha_answers[message.from_user.id] = {'correct': correct, 'attempts': 0}
    m = types.InlineKeyboardMarkup()
    for o in opts: m.add(types.InlineKeyboardButton(str(o), callback_data='captcha_' + str(o)))
    bot.send_message(message.chat.id, 'Привет! Подтверди, что ты не бот.\n\nСколько будет ' + str(a) + ' + ' + str(b) + '?', reply_markup=m)

@bot.callback_query_handler(func=lambda c: c.data.startswith('captcha_'))
def process_captcha(call):
    uid = call.from_user.id
    if uid not in captcha_answers:
        bot.answer_callback_query(call.id, 'Капча устарела, /start'); return
    ans = int(call.data.split('_')[1])
    if ans == captcha_answers[uid]['correct']:
        if not db.get_user(uid): db.save_user(uid, call.from_user.username or call.from_user.first_name, 'customer', [])
        db.verify_user(uid)
        safe_edit(call, '✅ Проверка пройдена!')
        send_home_screen(call.message.chat.id, 'Добро пожаловать! Выберите, что нужно сделать:')
        del captcha_answers[uid]
    else:
        captcha_answers[uid]['attempts'] += 1
        if captcha_answers[uid]['attempts'] >= 3:
            bot.send_message(call.message.chat.id, 'Много ошибок, попробуйте позже'); del captcha_answers[uid]
        else: bot.send_message(call.message.chat.id, 'Неверно, ещё раз')
    bot.answer_callback_query(call.id)

@bot.message_handler(commands=['menu'], chat_types=['private'])
def cmd_menu(message):
    send_home_screen(message.chat.id)


@bot.message_handler(chat_types=['private'], func=lambda message: (message.text or '').strip() == MAIN_MENU_BUTTON)
def persistent_menu_button(message):
    send_home_screen(message.chat.id)


@bot.callback_query_handler(func=lambda c: c.data == 'home')
def process_home(call):
    user_states.pop(call.from_user.id, None)
    safe_edit(call, '🏠 Главное меню', get_main_menu())
    bot.answer_callback_query(call.id)
@bot.callback_query_handler(func=lambda c: c.data == 'info')
def show_info(call):
    t = ('🏙️ Сервис взаимопомощи соседей.\n\n'
         '1️⃣ Создайте заявку через кнопки бота.\n'
         '2️⃣ Заявка появится в теме своей категории в группе мастеров.\n'
         '3️⃣ Принять её может только мастер, подписанный на эту категорию.\n'
         '4️⃣ После принятия заказчик и мастер связываются напрямую.\n\n'
         '⚠️ Не отправляйте в бот объявления, фото, видео или голосовые. '
         'Текст принимается только в ответ на запрос бота (описание, время, редактирование и необходимые действия). '
         'После принятия заявки фото можно отправить собеседнику напрямую.\n'
         'Максимум 3 активные заявки. Темы общей группы видны всем её участникам.')
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='home'))
    safe_edit(call, t, m)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == 'need_help')
def need_help(call):
    user_states[call.from_user.id] = {'state': 'waiting_for_category'}
    m = types.InlineKeyboardMarkup(row_width=1)
    for k, v in CATEGORIES.items():
        if v['enabled']:
            m.add(types.InlineKeyboardButton(v['name'], callback_data='cat_' + k))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='home'))
    safe_edit(call, '📝 Выберите категорию:', m)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith('cat_'))
def pick_cat(call):
    uid = call.from_user.id
    if user_states.get(uid, {}).get('state') != 'waiting_for_category':
        bot.answer_callback_query(call.id); return
    cat = call.data.split('_', 1)[1]
    category = CATEGORIES.get(cat)
    if not category or not category['enabled']:
        bot.answer_callback_query(call.id, 'Эта категория больше недоступна.', show_alert=True)
        return
    subs = category['sub']
    if not subs:
        user_states[uid] = {'state': 'waiting_for_text', 'category': cat, 'subcategory': 'Другое'}
        m = types.InlineKeyboardMarkup(row_width=2)
        m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='cancel_and_need_help'),
              types.InlineKeyboardButton('🏠 Главное', callback_data='cancel_and_home'))
        safe_edit(call, '📝 Опишите задачу (до 300 символов):\nКатегория: ' + CATEGORIES[cat]['name'], m)
    else:
        token = uuid.uuid4().hex[:12]
        user_states[uid] = {'state': 'waiting_for_subcategory', 'category': cat,
                            'sub_options': tuple(subs), 'sub_token': token}
        m = types.InlineKeyboardMarkup(row_width=1)
        for i, sub in enumerate(subs):
            m.add(types.InlineKeyboardButton(sub, callback_data=f'sub_{token}_{i}'))
        m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='need_help'))
        safe_edit(call, '📝 ' + CATEGORIES[cat]['name'] + '\nВыберите подкатегорию:', m)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith('sub_'))
def pick_sub(call):
    uid = call.from_user.id
    if user_states.get(uid, {}).get('state') != 'waiting_for_subcategory':
        bot.answer_callback_query(call.id); return
    state = user_states[uid]
    cat = state['category']
    category = CATEGORIES.get(cat)
    parts = call.data.split('_', 2)
    if (len(parts) != 3 or parts[1] != state['sub_token'] or not parts[2].isascii()
            or not parts[2].isdigit() or len(parts[2]) > 2
            or int(parts[2]) >= len(state['sub_options'])):
        bot.answer_callback_query(call.id, 'Выберите подкатегорию в актуальном меню.', show_alert=True)
        return
    sub = state['sub_options'][int(parts[2])]
    if not category or not category['enabled'] or sub not in category['sub']:
        bot.answer_callback_query(call.id, 'Этот раздел больше недоступен.', show_alert=True)
        return
    user_states[uid] = {'state': 'waiting_for_text', 'category': cat, 'subcategory': sub}
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='cancel_and_need_help'),
          types.InlineKeyboardButton('🏠 Главное', callback_data='cancel_and_home'))
    safe_edit(call, '📝 Опишите задачу (до 300 символов):\n' + category['name'] + ' - ' + sub, m)
    bot.answer_callback_query(call.id)

@bot.message_handler(func=lambda m: getattr(m.chat, 'type', 'private') == 'private' and user_states.get(m.from_user.id, {}).get('state') == 'waiting_for_text' and bool(getattr(m, 'text', None)))
def get_text(message):
    if len(message.text) > 300:
        bot.send_message(message.chat.id, '⚠️ Максимум 300 символов.'); return
    if 'http' in message.text.lower() or any(w in message.text.lower() for w in SPAM_WORDS):
        bot.send_message(message.chat.id, '❌ Ссылки и спам запрещены.'); return
    user_states[message.from_user.id].update({'text': message.text, 'state': 'waiting_for_timing'})
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('⚡ Срочно', callback_data='time_urgent'))
    m.add(types.InlineKeyboardButton('📅 Укажу время', callback_data='time_custom'))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='back_to_text'))
    bot.send_message(message.chat.id, '⏰ Когда нужно выполнить?', reply_markup=m)

@bot.callback_query_handler(func=lambda c: c.data == 'back_to_text')
def back_to_text(call):
    uid = call.from_user.id
    draft = user_states.get(uid, {})
    draft['state'] = 'waiting_for_text'
    user_states[uid] = draft
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='cancel_and_home'),
          types.InlineKeyboardButton('🏠 Главное', callback_data='cancel_and_home'))
    bot.send_message(call.message.chat.id, '✏️ Напишите текст задачи:', reply_markup=m)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data in ['time_urgent', 'time_custom'])
def pick_time(call):
    uid = call.from_user.id
    if user_states.get(uid, {}).get('state') != 'waiting_for_timing':
        bot.answer_callback_query(call.id); return
    if call.data == 'time_urgent':
        user_states[uid].update({'timing': '⚡ Срочно', 'state': 'waiting_for_contact'})
        safe_edit(call, '⏰ Время: ⚡ Срочно')
        ask_contact(call.message.chat.id, call.from_user.username)
    else:
        user_states[uid]['state'] = 'waiting_for_custom_time'
        m = types.InlineKeyboardMarkup(row_width=2)
        m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='cancel_and_home'),
              types.InlineKeyboardButton('🏠 Главное', callback_data='cancel_and_home'))
        safe_edit(call, '📅 Напишите дату и время (например: завтра в 18:00):', m)
    bot.answer_callback_query(call.id)

@bot.message_handler(func=lambda m: getattr(m.chat, 'type', 'private') == 'private' and user_states.get(m.from_user.id, {}).get('state') == 'waiting_for_custom_time' and bool(getattr(m, 'text', None)))
def get_custom_time(message):
    if len(message.text) > 50:
        bot.send_message(message.chat.id, '⚠️ Слишком длинно.'); return
    user_states[message.from_user.id].update({'timing': '📅 ' + message.text, 'state': 'waiting_for_contact'})
    ask_contact(message.chat.id, message.from_user.username)

def ask_contact(chat_id, username):
    contact_text = '@' + username if username else 'не задан (мастер увидит ссылку на профиль)'
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('✅ Подтвердить контакт', callback_data='confirm_contact'))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='back_to_timing_from_contact'))
    bot.send_message(chat_id, '👤 Ваш контакт для мастера: ' + contact_text, reply_markup=m)


@bot.callback_query_handler(func=lambda c: c.data == 'confirm_contact')
def confirm_contact(call):
    uid = call.from_user.id
    state = user_states.get(uid, {})
    if state.get('state') != 'waiting_for_contact':
        bot.answer_callback_query(call.id); return
    category = CATEGORIES.get(state['category'])
    if (not category or not category['enabled'] or
            (category['sub'] and state['subcategory'] not in category['sub']) or
            (not category['sub'] and state['subcategory'] != 'Другое')):
        bot.answer_callback_query(call.id, 'Категория изменилась. Выберите её заново.', show_alert=True)
        user_states.pop(uid, None)
        return
    username = call.from_user.username
    if username:
        contact = '@' + username
    else:
        contact = 'tg://user?id=' + str(uid)
    active = sum(1 for r in db.get_requests_by_user(uid) if r['status'] in ['new', 'accepted', 'in_progress'])
    if active >= 3:
        m = types.InlineKeyboardMarkup(row_width=1)
        m.add(types.InlineKeyboardButton('📋 Мои заявки', callback_data='my_requests_menu'))
        m.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
        bot.send_message(call.message.chat.id, '⚠️ У вас уже 3 активные заявки. Дождитесь выполнения или отмените одну из них.', reply_markup=m)
        user_states.pop(uid, None)
        bot.answer_callback_query(call.id); return
    rid = db.save_request(uid, call.from_user.username or call.from_user.first_name,
                          state['text'], state['category'], state['subcategory'], state.get('timing', 'Не указано'), contact)
    cat_name = CATEGORIES.get(state['category'], {}).get('name', state['category'])
    delivered = deliver_request_to_category(rid, {
        'category': state['category'], 'subcategory': state['subcategory'],
        'timing': state.get('timing', 'Не указано'), 'text': state['text'], 'user_id': uid,
    })
    if not delivered:
        db.update_request_status(rid, 'publication_failed', None, None)
        try:
            bot.send_message(ADMIN_ID, f'⚠️ Заявка №{rid} не опубликована в группе {MASTERS_GROUP_ID}; проверьте права бота и режим форума.')
        except Exception:
            pass
        bot.send_message(call.message.chat.id,
            '⚠️ Заявка сохранена, но публикация в группе мастеров не удалась.\n'
            'Не создавайте её повторно; администратор сможет проверить запись и повторить публикацию.')
    else:
        bot.send_message(call.message.chat.id,
            '✅ Заявка №' + str(rid) + ' опубликована в группе мастеров, тема «' + cat_name + '».\n'
            'Подписчики увидят её там; принять сможет только подписанный на категорию мастер.',
            reply_markup=get_main_menu())
    user_states.pop(uid, None)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == 'back_to_timing_from_contact')
def back_to_timing_from_contact(call):
    user_states[call.from_user.id]['state'] = 'waiting_for_timing'
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('⚡ Срочно', callback_data='time_urgent'))
    m.add(types.InlineKeyboardButton('📅 Укажу время', callback_data='time_custom'))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='back_to_text'))
    safe_edit(call, '⏰ Когда нужно выполнить?', m)
    bot.answer_callback_query(call.id)
@bot.callback_query_handler(func=lambda c: c.data == 'my_requests_menu')
def my_req_menu(call):
    db.archive_old_requests()
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('🟢 Активные', callback_data='my_req_active'))
    m.add(types.InlineKeyboardButton('⚪ Архив', callback_data='my_req_archive'))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='home'))
    safe_edit(call, '📋 Выберите раздел:', m)
    bot.answer_callback_query(call.id)

def build_requests_view(uid, statuses):
    cust = [r for r in db.get_requests_by_user(uid) if r['status'] in statuses]
    mast = [r for r in db.get_requests_by_master(uid) if r['status'] in statuses]
    lines, m = [], types.InlineKeyboardMarkup(row_width=2)
    if cust:
        lines.append('🔹 ВЫ ЗАКАЗЧИК:')
        for r in cust:
            cn = CATEGORIES.get(r['category'], {}).get('name', r['category'])
            lines.append(STATUS_EMOJI.get(r['status'], '❓') + ' №' + str(r['id']) + ' | ' + cn + ' | ' + r['text'][:30])
            if r['status'] == 'new':
                m.add(types.InlineKeyboardButton('✏️ Редактировать ' + str(r['id']), callback_data='edit_req_' + str(r['id'])),
                      types.InlineKeyboardButton('❌ Отменить ' + str(r['id']), callback_data='cancel_req_' + str(r['id'])))
            elif r['status'] == 'accepted':
                m.add(types.InlineKeyboardButton('❌ Отменить ' + str(r['id']), callback_data='cancel_req_' + str(r['id'])))
    if mast:
        lines.append('\n🔹 ВЫ МАСТЕР:')
        for r in mast:
            cn = CATEGORIES.get(r['category'], {}).get('name', r['category'])
            lines.append(STATUS_EMOJI.get(r['status'], '❓') + ' №' + str(r['id']) + ' | ' + cn + ' | ' + r['text'][:30])
            if r['status'] == 'accepted':
                m.add(types.InlineKeyboardButton('⚙️ В работу ' + str(r['id']), callback_data='progress_' + str(r['id'])),
                      types.InlineKeyboardButton('❌ Отказаться ' + str(r['id']), callback_data='cancel_after_' + str(r['id'])))
            elif r['status'] == 'in_progress':
                m.add(types.InlineKeyboardButton('✔️ Готово ' + str(r['id']), callback_data='confirm_done_' + str(r['id'])),
                      types.InlineKeyboardButton('❌ Отказаться ' + str(r['id']), callback_data='cancel_after_' + str(r['id'])))
    if not lines:
        m = types.InlineKeyboardMarkup(row_width=1)
        m.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
        m.add(types.InlineKeyboardButton('📝 Создать заявку', callback_data='need_help'))
        return '📭 Пусто', m
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='my_requests_menu'))
    m.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
    return '\n'.join(lines), m

@bot.callback_query_handler(func=lambda c: c.data in ['my_req_active', 'my_req_archive'])
def show_req_list(call):
    st = ['new', 'accepted', 'in_progress'] if call.data == 'my_req_active' else ['done', 'cancelled', 'archived']
    text, m = build_requests_view(call.from_user.id, st)
    safe_edit(call, text, m)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == 'master_settings')
def master_settings(call):
    safe_edit(call, '🛠️ Я могу помочь', get_master_settings_menu(db.get_user(call.from_user.id)))
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == 'unsubscribe_master')
def unsub_master(call):
    uid = call.from_user.id
    # Проверка на активные заказы
    active_orders = sum(1 for r in db.get_requests_by_master(uid) if r['status'] in ['accepted', 'in_progress'])
    if active_orders > 0:
        bot.answer_callback_query(call.id, '⚠️ Нельзя отписаться, пока есть активные заказы!', show_alert=True)
        return
    
    db.unsubscribe_master(uid)
    
    safe_edit(call, '🚫 Вы отписаны от уведомлений исполнителей.', get_main_menu())
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == 'edit_cats')
def edit_cats(call):
    user = db.get_user(call.from_user.id)
    sel = user.get('categories', []) if user and user['role'] == 'master' else []
    user_states[call.from_user.id] = {'state': 'waiting_for_categories', 'selected': sel}
    update_cats_keyboard(call.message, sel)
    bot.answer_callback_query(call.id)

def update_cats_keyboard(message, selected):
    m = types.InlineKeyboardMarkup(row_width=1)
    category_buttons = []
    for k, v in CATEGORIES.items():
        if not v['enabled']:
            continue
        label = '✅ ' + v['name'] if k in selected else '⭕ ' + v['name']
        category_buttons.append(types.InlineKeyboardButton(label, callback_data='toggle_' + k))
    for idx in range(0, len(category_buttons), 2):
        m.row(*category_buttons[idx:idx + 2])
    # Keep selection separate from navigation/actions for a clearer mobile layout.
    m.row(types.InlineKeyboardButton(FINISH_CATS_BUTTON, callback_data='finish_cats'))
    if selected: m.row(types.InlineKeyboardButton('🔄 Сбросить выбор', callback_data='reset_cats'))
    m.row(types.InlineKeyboardButton('◀️ Назад', callback_data='master_settings'))
    names = ', '.join(v['name'] for k, v in CATEGORIES.items() if k in selected and v['enabled']) or 'ничего'
    t = '🛠️ Выберите категории помощи (отметьте нужные):\n' + names + '\n\n──────────\nУправление выбором — кнопки ниже.'
    try: bot.edit_message_text(t, message.chat.id, message.message_id, reply_markup=m)
    except: bot.send_message(message.chat.id, t, reply_markup=m)

@bot.callback_query_handler(func=lambda c: c.data.startswith('toggle_'))
def toggle_cat(call):
    uid = call.from_user.id
    if user_states.get(uid, {}).get('state') != 'waiting_for_categories':
        bot.answer_callback_query(call.id); return
    cat = call.data.split('_', 1)[1]
    if not CATEGORIES.get(cat, {}).get('enabled'):
        bot.answer_callback_query(call.id, 'Эта категория отключена.', show_alert=True)
        return
    sel = user_states[uid]['selected']
    if cat in sel: sel.remove(cat)
    else: sel.append(cat)
    update_cats_keyboard(call.message, sel)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == 'reset_cats')
def reset_cats(call):
    uid = call.from_user.id
    if user_states.get(uid, {}).get('state') != 'waiting_for_categories':
        bot.answer_callback_query(call.id); return
    user_states[uid]['selected'] = []
    update_cats_keyboard(call.message, [])
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == 'finish_cats')
def finish_cats(call):
    uid = call.from_user.id
    state = user_states.get(uid, {})
    if state.get('state') != 'waiting_for_categories':
        bot.answer_callback_query(call.id); return
    sel = state.get('selected', [])
    # Retain subscriptions to hidden categories even after changing visible choices.
    user = db.get_user(uid)
    previous = (user.get('categories') or []) if user and user['role'] == 'master' else []
    sel = [k for k in sel if CATEGORIES.get(k, {}).get('enabled')]
    sel += [k for k in previous if k not in sel and not CATEGORIES.get(k, {}).get('enabled')]
    if not sel:
        bot.send_message(call.message.chat.id, '⚠️ Выберите хотя бы одну категорию!')
        bot.answer_callback_query(call.id); return
    db.save_user(uid, call.from_user.username or call.from_user.first_name, 'master', sel)
    
    # Отправка приглашения в группу мастеров
    invite_link = os.getenv('GROUP_INVITE_LINK', '')
    if invite_link:
        m_invite = types.InlineKeyboardMarkup(row_width=1)
        m_invite.add(types.InlineKeyboardButton('👥 Общая группа исполнителей', url=invite_link))
        m_invite.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
        bot.send_message(uid, '🎉 Подписка настроена! Заявки выбранных категорий публикуются в соответствующих темах общей группы. Подписка нужна, чтобы бот разрешил вам принять заявку; новые заявки в личку не пересылаются.\n\nГруппа исполнителей — общая: её участники могут видеть все опубликованные заявки. Откройте группу, чтобы просматривать и принимать заявки:', reply_markup=m_invite)
    
    safe_edit(call, '✅ Вы зарегистрированы как мастер!', get_main_menu())
    user_states.pop(uid, None)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith('accept_'))
def accept_req(call):
    # Accept buttons are actionable only on the canonical masters-group post.
    if getattr(getattr(call, 'message', None), 'chat', None) is None or call.message.chat.id != MASTERS_GROUP_ID:
        bot.answer_callback_query(call.id, 'Принимать заявки можно только в группе мастеров.', show_alert=True)
        return
    rid = int(call.data.split('_')[1])
    mid = call.from_user.id
    mun = call.from_user.username or call.from_user.first_name
    active = sum(1 for r in db.get_requests_by_master(mid) if r['status'] in ['accepted', 'in_progress'])
    if active >= 3:
        bot.answer_callback_query(call.id, 'Лимит: 3 активных заказа.', show_alert=True)
        return
    req = db.get_request(rid)
    if not req or req['status'] != 'new':
        bot.answer_callback_query(call.id, 'Заявка уже недоступна'); return
    if not db.accept_request_for_master(rid, mid, mun):
        bot.answer_callback_query(call.id, 'Заявка уже принята или ваша подписка не подходит.', show_alert=True)
        return
    req = db.get_request(rid)
    close_published_request_copies(
        rid, request_post_text(rid, req, status='accepted'),
        reply_markup=types.InlineKeyboardMarkup(),
    )
    try:
        m_nav = types.InlineKeyboardMarkup(row_width=1)
        m_nav.add(types.InlineKeyboardButton('📞 Связаться с мастером', url='tg://user?id=' + str(mid)))
        m_nav.add(types.InlineKeyboardButton('📋 Мои заказы', callback_data='my_requests_menu'))
        m_nav.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
        bot.send_message(req['user_id'], '🔔 Вашу заявку №' + str(rid) + ' принял мастер ' + mun + '.\nВ ближайшее время он свяжется с Вами или напишите сами.', reply_markup=m_nav)
    except: pass
    cn = CATEGORIES.get(req['category'], {}).get('name', req['category'])
    msg = '🎉 Вы приняли заказ №' + str(rid) + '!\n📂 ' + cn + '\n📝 ' + req['text'] + '\n⏰ ' + str(req.get('timing', 'Не указано'))
    msg += '\n👤 Контакт: ' + str(req.get('contact', 'не указан'))
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('📞 Связаться с заказчиком', url='tg://user?id=' + str(req['user_id'])))
    m.add(types.InlineKeyboardButton('⚙️ В работу', callback_data='progress_' + str(rid)))
    m.add(types.InlineKeyboardButton('❌ Отказаться', callback_data='cancel_after_' + str(rid)))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='home'))
    bot.send_message(mid, msg, reply_markup=m)
    bot.answer_callback_query(call.id, 'Заказ принят!')

@bot.callback_query_handler(func=lambda c: c.data.startswith('progress_'))
def progress_req(call):
    rid = int(call.data.split('_')[1])
    req = db.get_request(rid)
    if (not req or req.get('master_id') != call.from_user.id or
            req.get('status') not in ('accepted', 'in_progress')):
        bot.answer_callback_query(call.id, 'Заявка уже недоступна для этого действия.', show_alert=True)
        return
    if req.get('status') == 'accepted':
        db.update_request_status(rid, 'in_progress')
    req = db.get_request(rid)
    close_published_request_copies(
        rid, request_post_text(rid, req, status='in_progress'),
        reply_markup=types.InlineKeyboardMarkup(),
    )
    try:
        m_nav = types.InlineKeyboardMarkup(row_width=1)
        m_nav.add(types.InlineKeyboardButton('📋 Мои заказы', callback_data='my_requests_menu'))
        m_nav.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
        bot.send_message(req['user_id'], '🔔 Мастер приступил к заявке №' + str(rid), reply_markup=m_nav)
    except: pass
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('✔️ Готово', callback_data='confirm_done_' + str(rid)))
    m.add(types.InlineKeyboardButton('❌ Отказаться', callback_data='cancel_after_' + str(rid)))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='home'))
    safe_edit(call, '⚙️ Заказ №' + str(rid) + ' в работе.', m)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith('confirm_done_'))
def confirm_done(call):
    rid = int(call.data.split('_')[2])
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('✅ Да, завершить', callback_data='do_done_' + str(rid)))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='progress_' + str(rid)))
    safe_edit(call, '⚠️ Уверены, что работа выполнена?', m)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith('do_done_'))
def do_done(call):
    rid = int(call.data.split('_')[2])
    req = db.get_request(rid)
    if (not req or req.get('master_id') != call.from_user.id or req.get('status') != 'in_progress'):
        bot.answer_callback_query(call.id, 'Заявка уже недоступна для этого действия.', show_alert=True)
        return
    db.update_request_status(rid, 'done')
    req = db.get_request(rid)
    close_published_request_copies(
        rid, request_post_text(rid, req, status='done'),
        reply_markup=types.InlineKeyboardMarkup(),
    )
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('⭐ Отлично (5)', callback_data='rate_5_' + str(rid)))
    m.add(types.InlineKeyboardButton('👎 Плохо (1)', callback_data='rate_1_' + str(rid)))
    m.add(types.InlineKeyboardButton('📋 Мои заказы', callback_data='my_requests_menu'))
    m.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
    try: bot.send_message(req['user_id'], '🎉 Заказ №' + str(rid) + ' выполнен! Оцените мастера:', reply_markup=m)
    except: pass
    safe_edit(call, '✔️ Заказ №' + str(rid) + ' завершён!', get_main_menu())
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith('rate_'))
def rate_req(call):
    p = call.data.split('_')
    req = db.get_request(int(p[2]))
    if req and req.get('master_id'): db.update_rating(req['master_id'], int(p[1]))
    safe_edit(call, 'Спасибо за оценку! 🤝', get_main_menu())
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith('cancel_after_'))
def cancel_after(call):
    rid = int(call.data.split('_')[2])
    req = db.get_request(rid)
    if (not req or req.get('master_id') != call.from_user.id or
            req.get('status') not in ('accepted', 'in_progress')):
        bot.answer_callback_query(call.id, 'Эта заявка уже не закреплена за вами.', show_alert=True)
        return
    user_states[call.from_user.id] = {'state': 'waiting_for_comment', 'rid': rid}
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='progress_' + str(rid)))
    safe_edit(call, '⚠️ Напишите причину отказа. Её увидят заказчик и участники группы мастеров:', m)
    bot.answer_callback_query(call.id)

@bot.message_handler(func=lambda m: getattr(m.chat, 'type', 'private') == 'private' and user_states.get(m.from_user.id, {}).get('state') == 'waiting_for_comment' and bool(getattr(m, 'text', None)))
def get_cancel_comment(message):
    uid = message.from_user.id
    rid = user_states[uid]['rid']
    reason = message.text.strip()
    if not reason or len(reason) > 500:
        bot.send_message(message.chat.id, 'Укажите причину текстом до 500 символов.')
        return
    if not db.reopen_after_master_refusal(rid, uid, reason):
        user_states.pop(uid, None)
        bot.send_message(message.chat.id, 'Заявка больше не закреплена за вами.')
        return
    req = db.get_request(rid)
    reopened = req
    existing_publications = db.get_publication_messages(rid)
    if existing_publications or reopened.get('group_message_id'):
        close_published_request_copies(
            rid, '🔄 Заявка снова открыта после отказа исполнителя.\n' +
            request_post_text(rid, reopened, status='new'),
            reply_markup=request_post_markup(rid, 'new'),
        )
    else:
        deliver_request_to_category(rid, reopened, notice='🔄 Заявка снова доступна после отказа исполнителя')
    try:
        m_nav = types.InlineKeyboardMarkup(row_width=1)
        m_nav.add(types.InlineKeyboardButton('📋 Мои заказы', callback_data='my_requests_menu'))
        m_nav.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
        bot.send_message(req['user_id'], '⚠️ Мастер отказался от заявки №' + str(rid) + '. Она снова в поиске.\nПричина: ' + reason, reply_markup=m_nav)
    except: pass
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='my_req_active'))
    bot.send_message(message.chat.id, '✅ Заявка возвращена подписчикам её категории.', reply_markup=m)
    user_states.pop(uid, None)

@bot.callback_query_handler(func=lambda c: c.data.startswith('cancel_req_'))
def cancel_req_customer(call):
    rid = int(call.data.split('_')[2])
    req = db.get_request(rid)
    if not req or req['user_id'] != call.from_user.id:
        bot.answer_callback_query(call.id, 'Не ваша заявка'); return
    if req['status'] not in ['new', 'accepted']:
        bot.answer_callback_query(call.id, 'Нельзя отменить'); return
    user_states[call.from_user.id] = {'state': 'waiting_for_cancel_comment', 'rid': rid}
    safe_edit(call, '⚠️ Напишите причину отмены заявки №' + str(rid) + ':')
    bot.answer_callback_query(call.id)

@bot.message_handler(func=lambda m: getattr(m.chat, 'type', 'private') == 'private' and user_states.get(m.from_user.id, {}).get('state') == 'waiting_for_cancel_comment' and bool(getattr(m, 'text', None)))
def get_cancel_comment_customer(message):
    uid = message.from_user.id
    rid = user_states[uid]['rid']
    req = db.get_request(rid)
    db.update_request_status(rid, 'cancelled', None, None)
    close_published_request_copies(rid, '❌ Заявка №' + str(rid) + ' отменена заказчиком.', reply_markup=types.InlineKeyboardMarkup())
    if req.get('master_id'):
        try:
            m_master = types.InlineKeyboardMarkup(row_width=2)
            m_master.add(types.InlineKeyboardButton('📋 Мои заказы', callback_data='my_requests_menu'),
                        types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
            bot.send_message(req['master_id'], '⚠️ Заказчик отменил заявку №' + str(rid) + '. Причина: ' + message.text, reply_markup=m_master)
        except: pass
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='my_req_active'))
    bot.send_message(message.chat.id, '❌ Заявка №' + str(rid) + ' отменена.', reply_markup=m)
    user_states.pop(uid, None)

@bot.callback_query_handler(func=lambda c: c.data.startswith('edit_req_'))
def edit_req(call):
    rid = int(call.data.split('_')[2])
    req = db.get_request(rid)
    if not req or req['user_id'] != call.from_user.id:
        bot.answer_callback_query(call.id, 'Не ваша'); return
    if req['status'] != 'new':
        bot.answer_callback_query(call.id, 'Только новые заявки'); return
    user_states[call.from_user.id] = {'state': 'editing_text', 'rid': rid}
    safe_edit(call, '✏️ Новый текст (до 300 символов):')
    bot.answer_callback_query(call.id)

@bot.message_handler(func=lambda m: getattr(m.chat, 'type', 'private') == 'private' and user_states.get(m.from_user.id, {}).get('state') == 'editing_text' and bool(getattr(m, 'text', None)))
def save_edited_text(message):
    uid = message.from_user.id
    rid = user_states[uid]['rid']
    if len(message.text) > 300:
        bot.send_message(message.chat.id, '⚠️ Длинно.'); return
    req = db.get_request(rid)
    
    # Сохраняем историю редакций
    from datetime import datetime
    timestamp = datetime.now().strftime('%d.%m.%Y %H:%M')
    db.add_edit_history(rid, message.text, timestamp)
    
    # Обновляем текст заявки
    db.update_request_text(rid, message.text)
    
    # Update the single canonical group post; do not publish a duplicate.
    req = db.get_request(rid)
    if req and (req.get('group_message_id') or db.get_publication_messages(rid)):
        close_published_request_copies(
            rid,
            request_post_text(rid, req, status=req.get('status', 'new')),
            reply_markup=request_post_markup(rid, req.get('status', 'new')),
        )

    # Уведомляем мастера (если он уже принял заявку)
    if req.get('master_id'):
        try:
            m_nav = types.InlineKeyboardMarkup(row_width=2)
            m_nav.add(types.InlineKeyboardButton('📋 Мои заказы', callback_data='my_requests_menu'),
                     types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
            bot.send_message(req['master_id'], '⚠️ Заказчик изменил заявку №' + str(rid) + ':\n' + message.text, reply_markup=m_nav)
        except: pass
    
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='my_req_active'))
    bot.send_message(message.chat.id, '✅ Текст обновлён!', reply_markup=m)
    user_states.pop(uid, None)

# ==================== АДМИНКА ====================
def admin_only(func):
    def wrapper(call_or_message):
        chat = getattr(getattr(call_or_message, 'message', call_or_message), 'chat', None)
        if getattr(chat, 'type', 'private') != 'private':
            if hasattr(call_or_message, 'data'):
                bot.answer_callback_query(call_or_message.id, 'Админ-меню доступно только в личном чате.')
            return
        uid = call_or_message.from_user.id
        if uid != ADMIN_ID:
            if hasattr(call_or_message, 'data'):
                bot.answer_callback_query(call_or_message.id, '⛔ Нет доступа')
            else:
                bot.send_message(call_or_message.chat.id, '⛔ Нет доступа')
            return
        return func(call_or_message)
    return wrapper

@bot.message_handler(commands=['admin'])
@admin_only
def cmd_admin(message):
    user_states.pop(message.from_user.id, None)
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('🗂 Категории', callback_data='catalog:list:0'))
    m.add(types.InlineKeyboardButton('📊 Статистика', callback_data='admin_stats'))
    m.add(types.InlineKeyboardButton('👥 Пользователи', callback_data='admin_users'))
    m.add(types.InlineKeyboardButton('📋 Заявки', callback_data='admin_requests'))
    m.add(types.InlineKeyboardButton('📢 Рассылки', callback_data='admin_broadcast'))
    bot.send_message(message.chat.id, '🔐 Панель администратора', reply_markup=m)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_home')
@admin_only
def admin_home(call):
    user_states.pop(call.from_user.id, None)
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('🗂 Категории', callback_data='catalog:list:0'))
    m.add(types.InlineKeyboardButton('📊 Статистика', callback_data='admin_stats'))
    m.add(types.InlineKeyboardButton('👥 Пользователи', callback_data='admin_users'))
    m.add(types.InlineKeyboardButton('📋 Заявки', callback_data='admin_requests'))
    m.add(types.InlineKeyboardButton('📢 Рассылки', callback_data='admin_broadcast'))
    safe_edit(call, '🔐 Панель администратора', m)

# Category admin screens run only behind the existing private-chat admin check.
_catalog_lock = RLock()


def catalog_buttons(*buttons):
    markup = types.InlineKeyboardMarkup(row_width=1)
    for label, data in buttons:
        markup.add(types.InlineKeyboardButton(label, callback_data=data))
    return markup


def catalog_opening_text(category):
    subcategories = ', '.join(category['sub'])
    return (f'📢 Открыта новая категория: «{category["name"]}»\n'
            f'Подкатегории: {subcategories}\n\n'
            f'Чтобы принимать заявки, откройте личный чат с ботом: {MAIN_MENU_BUTTON} → '
            f'{HELP_BUTTON} → {EDIT_CATS_BUTTON} → отметьте нужные категории → {FINISH_CATS_BUTTON}.\n'
            f'Если вы ещё не мастер, выберите «{BECOME_MASTER_BUTTON}» вместо «{EDIT_CATS_BUTTON}».')


def send_catalog_announcements(key):
    # General is addressed without message_thread_id; topic 1 is not passed to sendMessage.
    for row in catalog_announcements(key):
        bot.send_message(MASTERS_GROUP_ID, row['body'])
        mark_catalog_announcement_sent(row['id'])


def prepare_catalog_topic(key, name):
    thread_id = db.get_category_topic(key, MASTERS_GROUP_ID)
    if not thread_id:
        thread_id = bot.create_forum_topic(MASTERS_GROUP_ID, name).message_thread_id
        db.save_category_topic(key, MASTERS_GROUP_ID, thread_id)
    else:
        try:
            bot.edit_forum_topic(MASTERS_GROUP_ID, thread_id, name=name)
        except Exception as exc:
            if not topic_unchanged(exc):
                raise


def catalog_card(call, key):
    category = CATEGORIES[key]
    bound = db.get_category_topic(key, MASTERS_GROUP_ID)
    status = 'Включена' if category['enabled'] else ('Черновик' if category['draft'] else 'Отключена')
    subs = ', '.join(category['sub']) or 'нет'
    buttons = [('Переименовать', f'catalog:name:{key}'),
               ('Изменить список подкатегорий', f'catalog:subs:{key}')]
    if category['enabled']:
        buttons.append(('Отключить', f'catalog:disable:{key}'))
    elif category['draft'] or not bound:
        buttons.append(('Открыть категорию', f'catalog:open:{key}'))
    else:
        buttons.append(('Включить', f'catalog:enable:{key}'))
    if catalog_announcements(key):
        buttons.append(('Отправить ожидающие объявления', f'catalog:retry:{key}'))
    buttons.append(('Назад к категориям', 'catalog:list:0'))
    safe_edit(call, f'{category["name"]} — {status}\nПодкатегории: {subs}', catalog_buttons(*buttons))


@bot.callback_query_handler(func=lambda c: c.data.startswith('catalog:'))
@admin_only
def admin_catalog(call):
    global CATEGORIES
    with _catalog_lock:
        uid = call.from_user.id
        parts = call.data.split(':')
        if len(parts) != 3:
            bot.answer_callback_query(call.id); return
        _, action, key = parts
        if action == 'apply':
            state = user_states.get(uid, {})
            if state.get('state') != 'catalog_confirm' or state.get('token') != key:
                bot.answer_callback_query(call.id, 'Это подтверждение устарело.', show_alert=True)
                return
            op, cat, payload = state['operation'], state['key'], state['payload']
            try:
                before = CATEGORIES.get(cat, {})
                announcement = None
                if op == 'new':
                    create_catalog_category(cat, payload['name'], payload['subcategories'])
                elif op == 'open':
                    if before['enabled'] or not before['sub']:
                        raise ValueError('Для открытия нужны черновик и хотя бы одна подкатегория.')
                    prepare_catalog_topic(cat, before['name'])
                    update_catalog_category(cat, enabled=True, opened=True,
                                            announcement=catalog_opening_text(before))
                else:
                    if op == 'name' and db.get_category_topic(cat, MASTERS_GROUP_ID):
                        prepare_catalog_topic(cat, payload['name'])
                    if op == 'subs' and before['enabled']:
                        previous = {sub.casefold() for sub in before['sub']}
                        added = [sub for sub in payload['subcategories'] if sub.casefold() not in previous]
                        if added:
                            announcement = (f'📢 Новые подкатегории в «{before["name"]}»: '
                                            + ', '.join(added)
                                            + '.\nПодписанным на основную категорию ничего менять не нужно.')
                    update_catalog_category(cat, announcement=announcement, **payload)
                CATEGORIES = seed_and_load_categories({})
            except ValueError as exc:
                bot.answer_callback_query(call.id, str(exc)[:180], show_alert=True); return
            except Exception as exc:
                log_topic_error(cat, exc)
                bot.answer_callback_query(call.id, 'Не удалось завершить изменение. Проверьте журнал и повторите.', show_alert=True)
                return
            user_states.pop(uid, None)
            if op == 'open' or announcement:
                try:
                    send_catalog_announcements(cat)
                except Exception as exc:
                    log_topic_error('объявление', exc)
                    catalog_card(call, cat)
                    bot.answer_callback_query(call.id, 'Категория сохранена. Объявление в очереди; повторите отправку из карточки.', show_alert=True)
                    return
            catalog_card(call, cat)
        elif action == 'retry' and key in CATEGORIES:
            try:
                send_catalog_announcements(key)
            except Exception as exc:
                log_topic_error('объявление', exc)
                bot.answer_callback_query(call.id, 'Не удалось отправить объявление. Оно осталось в очереди.', show_alert=True)
                return
            catalog_card(call, key)
        elif action == 'open' and key in CATEGORIES and not CATEGORIES[key]['enabled']:
            catalog_confirm(call.message.chat.id, uid, 'open', key, {},
                            'Открыть категорию, настроить её тему и объявить об этом в «Информации»?')
        elif action == 'list' and key.isascii() and key.isdigit() and len(key) <= 6:
            user_states.pop(uid, None)
            items = list(CATEGORIES.items())
            page = min(int(key), max(0, (len(items) - 1) // 12))
            buttons = [('Добавить категорию', 'catalog:new:-')]
            buttons += [(('✅ ' if item['enabled'] else '⚪ ') + item['name'], f'catalog:show:{cat}')
                        for cat, item in items[page * 12:(page + 1) * 12]]
            if page:
                buttons.append(('Предыдущая страница', f'catalog:list:{page - 1}'))
            if (page + 1) * 12 < len(items):
                buttons.append(('Следующая страница', f'catalog:list:{page + 1}'))
            buttons.append(('Назад в админку', 'admin_home'))
            safe_edit(call, 'Категории: ✅ включена, ⚪ отключена или черновик.', catalog_buttons(*buttons))
        elif action == 'show' and key in CATEGORIES:
            user_states.pop(uid, None)
            catalog_card(call, key)
        elif action == 'new' or (action in ('name', 'subs') and key in CATEGORIES):
            user_states[uid] = {'state': 'catalog_input', 'operation': action, 'key': key}
            prompt = {'new': 'Первая строка — название категории. Далее перечислите подкатегории: по одной на строку.',
                      'name': 'Отправьте новое название категории.',
                      'subs': 'Отправьте полный обновлённый список: по одной подкатегории на строку. Чтобы убрать все, отправьте «-».'}[action]
            if action == 'subs' and CATEGORIES[key]['sub']:
                prompt += '\n\nТекущий список:\n' + '\n'.join(CATEGORIES[key]['sub'])
            safe_edit(call, prompt, catalog_buttons(('Отмена', 'catalog:list:0')))
        elif action in ('disable', 'enable') and key in CATEGORIES:
            if action == 'enable' and (CATEGORIES[key]['draft'] or not db.get_category_topic(key, MASTERS_GROUP_ID)):
                bot.answer_callback_query(call.id, 'Сначала нужна тема категории.', show_alert=True); return
            text = ('Скрыть категорию для новых заявок? Старые заявки, тема и подписки останутся.'
                    if action == 'disable' else 'Снова показывать категорию в меню?')
            catalog_confirm(call.message.chat.id, uid, action, key, {'enabled': action == 'enable'}, text)
        else:
            bot.answer_callback_query(call.id, 'Действие недоступно.'); return
        bot.answer_callback_query(call.id)


def catalog_confirm(chat_id, uid, operation, key, payload, text):
    token = uuid.uuid4().hex
    user_states[uid] = {'state': 'catalog_confirm', 'operation': operation,
                        'key': key, 'payload': payload, 'token': token}
    back = f'catalog:show:{key}' if key in CATEGORIES else 'catalog:list:0'
    bot.send_message(chat_id, text, reply_markup=catalog_buttons(
        ('Подтвердить', f'catalog:apply:{token}'), ('Отмена', back)))


@bot.message_handler(content_types=['text'], chat_types=['private'], func=lambda m:
    m.from_user.id == ADMIN_ID and bool(m.text) and not m.text.startswith('/') and
    user_states.get(m.from_user.id, {}).get('state') == 'catalog_input')
@admin_only
def admin_catalog_text(message):
    with _catalog_lock:
        uid = message.from_user.id
        state = user_states.get(uid, {})
        if state.get('state') != 'catalog_input':
            return
        lines = [line.strip() for line in message.text.splitlines() if line.strip()]
        op, key = state['operation'], state['key']
        name = lines[0] if lines and op in ('new', 'name') else ''
        subs = lines[1:] if op == 'new' else ([] if lines == ['-'] else lines) if op == 'subs' else []
        if (not lines or (op in ('new', 'name') and not 1 <= len(name) <= 100) or
                (op == 'new' and not subs) or (op == 'name' and len(lines) != 1) or
                len(subs) > 40 or any(len(x) > 60 for x in subs) or
                len({x.casefold() for x in subs}) != len(subs)):
            bot.send_message(message.chat.id, 'Проверьте ввод: название до 100 символов, до 40 неповторяющихся подкатегорий по 60 символов. Для новой категории нужна хотя бы одна подкатегория.')
            return
        payload = {}
        if op in ('new', 'name'):
            payload['name'] = name
        if op in ('new', 'subs'):
            payload['subcategories'] = subs
        if op == 'new':
            key = 'c' + uuid.uuid4().hex[:19]
        title = name or CATEGORIES[key]['name']
        preview = f'{title}\nПодкатегории: ' + (', '.join(payload.get('subcategories', CATEGORIES.get(key, {}).get('sub', []))) or 'нет')
        if op == 'new':
            preview += '\nКатегория будет сохранена как черновик.'
        catalog_confirm(message.chat.id, uid, op, key, payload, preview)


@bot.callback_query_handler(func=lambda c: c.data == 'admin_stats')
@admin_only
def admin_stats(call):
    s = db.get_stats()
    text = '📊 *Статистика системы*\n\n'
    text += '👥 *Пользователи:*\n'
    text += '  Всего: ' + str(s['total_users']) + '\n'
    text += '  Мастера: ' + str(s['masters']) + '\n'
    text += '  Заказчики: ' + str(s['customers']) + '\n'
    text += '  Забанено: ' + str(s['banned']) + '\n\n'
    text += '📋 *Заявки:*\n'
    text += '  Всего: ' + str(s['req_total']) + '\n'
    text += '  Сегодня: ' + str(s['req_today']) + '\n'
    text += '  Новые: ' + str(s['req_new']) + '\n'
    text += '  Приняты: ' + str(s['req_accepted']) + '\n'
    text += '  В работе: ' + str(s['req_in_progress']) + '\n'
    text += '  Выполнены: ' + str(s['req_done']) + '\n'
    text += '  Отменены: ' + str(s['req_cancelled'])
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('◀️ Назад в админку', callback_data='admin_home'))
    m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
    bot.answer_callback_query(call.id)
    try:
        bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=m, parse_mode='Markdown')
    except:
        bot.edit_message_text(text.replace('*', '').replace('_', ''), call.message.chat.id, call.message.message_id, reply_markup=m)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_users')
@admin_only
def admin_users(call):
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('🔍 Поиск по ID', callback_data='admin_find_id'))
    m.add(types.InlineKeyboardButton('🔍 Поиск по @username', callback_data='admin_find_un'))
    m.add(types.InlineKeyboardButton('🚫 Список забаненных', callback_data='admin_banned_list'))
    m.add(types.InlineKeyboardButton('◀️ Назад в админку', callback_data='admin_home'))
    m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
    safe_edit(call, '👥 Управление пользователями\n\nЧто нужно сделать?', m)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_find_id')
@admin_only
def admin_find_id(call):
    user_states[call.from_user.id] = {'state': 'admin_waiting_id'}
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton('◀️ Отмена', callback_data='admin_users'))
    safe_edit(call, 'Введите ID пользователя (число):', m)

@bot.message_handler(func=lambda m: getattr(m.chat, 'type', 'private') == 'private' and user_states.get(m.from_user.id, {}).get('state') == 'admin_waiting_id' and bool(getattr(m, 'text', None)))
@admin_only
def admin_process_id(message):
    try:
        uid = int(message.text.strip())
    except:
        bot.send_message(message.chat.id, '⚠️ ID должен быть числом. Попробуйте ещё раз или /admin для выхода.')
        return
    user = db.get_user(uid)
    if not user:
        m = types.InlineKeyboardMarkup(row_width=1)
        m.add(types.InlineKeyboardButton('🔐 В админку', callback_data='admin_home'))
        m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
        bot.send_message(message.chat.id, '❌ Пользователь не найден.', reply_markup=m)
        user_states.pop(message.from_user.id, None)
        return
    user_states[message.from_user.id] = {'state': 'admin_view_user', 'uid': uid}
    show_user_card(message.chat.id, user)

def show_user_card(chat_id, user):
    role_emoji = {'master': '🛠', 'customer': '🆘', 'admin': '👑'}.get(user.get('role'), '❓')
    ban_emoji = '🚫 ЗАБАНЕН' if user.get('is_banned') else '✅ активен'
    cats = user.get('categories', [])
    cats_text = ', '.join([CATEGORIES.get(c, {}).get('name', c) for c in cats]) if cats else '—'
    text = '👤 *Карточка пользователя*\n\n'
    text += 'ID: `' + str(user['user_id']) + '`\n'
    text += 'Имя: ' + str(user.get('username', '—')) + '\n'
    text += 'Роль: ' + role_emoji + ' ' + str(user.get('role', '—')) + '\n'
    text += 'Статус: ' + ban_emoji + '\n'
    text += 'Категории: ' + cats_text + '\n'
    text += 'Верифицирован: ' + ('✅' if user.get('is_verified') else '❌')
    m = types.InlineKeyboardMarkup(row_width=2)
    if user.get('is_banned'):
        m.add(types.InlineKeyboardButton('✅ Разбанить', callback_data='admin_unban_' + str(user['user_id'])))
    else:
        m.add(types.InlineKeyboardButton('🚫 Забанить', callback_data='admin_ban_' + str(user['user_id'])))
    if user.get('role') == 'master':
        m.add(types.InlineKeyboardButton('🔄 → Заказчик', callback_data='admin_role_customer_' + str(user['user_id'])))
    elif user.get('role') == 'customer':
        m.add(types.InlineKeyboardButton('🔄 → Мастер', callback_data='admin_role_master_' + str(user['user_id'])))
    m.add(types.InlineKeyboardButton('◀️ К пользователям', callback_data='admin_users'))
    m.add(types.InlineKeyboardButton('🏠 Админка', callback_data='admin_home'))
    m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
    try:
        bot.send_message(chat_id, text, reply_markup=m, parse_mode='Markdown')
    except:
        bot.send_message(chat_id, text.replace('*', '').replace('`', ''), reply_markup=m)

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_ban_'))
@admin_only
def admin_ban(call):
    uid = int(call.data.split('_')[2])
    db.ban_user(uid)
    bot.answer_callback_query(call.id, '🚫 Пользователь забанен')
    user = db.get_user(uid)
    if user: show_user_card(call.message.chat.id, user)

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_unban_'))
@admin_only
def admin_unban(call):
    uid = int(call.data.split('_')[2])
    db.unban_user(uid)
    bot.answer_callback_query(call.id, '✅ Пользователь разбанен')
    user = db.get_user(uid)
    if user: show_user_card(call.message.chat.id, user)

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_role_'))
@admin_only
def admin_change_role(call):
    parts = call.data.split('_')
    new_role = parts[2]
    uid = int(parts[3])
    db.change_role(uid, new_role)
    bot.answer_callback_query(call.id, '✅ Роль изменена на ' + new_role)
    user = db.get_user(uid)
    if user: show_user_card(call.message.chat.id, user)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_find_un')
@admin_only
def admin_find_un(call):
    user_states[call.from_user.id] = {'state': 'admin_waiting_un'}
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton('◀️ Отмена', callback_data='admin_users'))
    safe_edit(call, 'Введите @username (без @):', m)

@bot.message_handler(func=lambda m: getattr(m.chat, 'type', 'private') == 'private' and user_states.get(m.from_user.id, {}).get('state') == 'admin_waiting_un' and bool(getattr(m, 'text', None)))
@admin_only
def admin_process_un(message):
    un = message.text.strip().lstrip('@')
    user = db.get_user_by_username(un)
    if not user:
        m = types.InlineKeyboardMarkup(row_width=1)
        m.add(types.InlineKeyboardButton('🔐 В админку', callback_data='admin_home'))
        m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
        bot.send_message(message.chat.id, '❌ Пользователь не найден.', reply_markup=m)
        user_states.pop(message.from_user.id, None)
        return
    user_states[message.from_user.id] = {'state': 'admin_view_user', 'uid': user['user_id']}
    show_user_card(message.chat.id, user)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_banned_list')
@admin_only
def admin_banned_list(call):
    rows = db.get_banned_users()
    if not rows:
        text = '📭 Забаненных пользователей нет.'
    else:
        text = '🚫 *Забаненные пользователи:*\n\n'
        for r in rows:
            text += '`' + str(r[0]) + '` — ' + str(r[1] or '—') + '\n'
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('◀️ К пользователям', callback_data='admin_users'))
    m.add(types.InlineKeyboardButton('🏠 Админка', callback_data='admin_home'))
    m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
    try:
        safe_edit(call, text, m)
    except:
        safe_edit(call, text.replace('*', '').replace('`', ''), m)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_requests')
@admin_only
def admin_requests(call):
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('🆕 Новые', callback_data='admin_req_new'))
    m.add(types.InlineKeyboardButton('✅ Принятые', callback_data='admin_req_accepted'))
    m.add(types.InlineKeyboardButton('⚙️ В работе', callback_data='admin_req_in_progress'))
    m.add(types.InlineKeyboardButton('✔️ Выполненные', callback_data='admin_req_done'))
    m.add(types.InlineKeyboardButton('❌ Отменённые', callback_data='admin_req_cancelled'))
    m.add(types.InlineKeyboardButton('📋 Все', callback_data='admin_req_all'))
    m.add(types.InlineKeyboardButton('📦 Архивировать активные заявки', callback_data='admin_archive_confirm'))
    m.add(types.InlineKeyboardButton('🧹 Очистить все тестовые заявки', callback_data='admin_clear_confirm'))
    m.add(types.InlineKeyboardButton('◀️ Назад в админку', callback_data='admin_home'))
    m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
    safe_edit(call, '📋 Фильтр заявок:', m)

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_req_'))
@admin_only
def admin_req_list(call):
    status_map = {
        'new': '🆕 Новые', 'accepted': '✅ Принятые', 'in_progress': '⚙️ В работе',
        'done': '✔️ Выполненные', 'cancelled': '❌ Отменённые', 'all': None
    }
    key = call.data.split('_', 2)[2]
    if key == 'all':
        status = '📋 Все'
        status_val = None
    else:
        status = status_map.get(key, '❓')
        status_val = key
    reqs = db.get_requests_filtered(status_val, limit=10)
    if not reqs:
        text = '📭 Заявок нет.'
    else:
        text = status + ' заявки (последние 10):\n\n'
        for r in reqs:
            emoji = STATUS_EMOJI.get(r['status'], '❓')
            text += emoji + ' №' + str(r['id']) + ' | ' + str(r.get('username', '?')) + ' | ' + str(r.get('category', '?')) + '\n'
            text += '   ' + str(r.get('text', '')[:50]) + '...\n'
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('◀️ К фильтрам', callback_data='admin_requests'))
    m.add(types.InlineKeyboardButton('🏠 Админка', callback_data='admin_home'))
    m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
    safe_edit(call, text, m)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_archive_confirm')
@admin_only
def admin_archive_confirm(call):
    count = len(db.get_active_requests_for_admin())
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('Да, архивировать ' + str(count), callback_data='admin_archive_execute'))
    m.add(types.InlineKeyboardButton('Нет, назад', callback_data='admin_requests'))
    safe_edit(call, 'Архивировать все новые, принятые и выполняемые заявки? Записи останутся в базе и статистике.', m)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_archive_execute')
@admin_only
def admin_archive_execute(call):
    rows = db.get_active_requests_for_admin()
    db.archive_active_requests()
    for row in rows:
        close_published_request_copies(
            row['id'], request_post_text(row['id'], row, status='archived'),
            reply_markup=types.InlineKeyboardMarkup(),
        )
    safe_edit(call, '📦 В архив перемещено заявок: ' + str(len(rows)), get_main_menu())
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_clear_confirm')
@admin_only
def admin_clear_confirm(call):
    count = db.get_stats()['req_total']
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('⚠️ Да, удалить все ' + str(count), callback_data='admin_clear_execute'))
    m.add(types.InlineKeyboardButton('Отмена', callback_data='admin_requests'))
    safe_edit(call, 'Будут удалены все записи заявок, включая тестовые, и бот постарается удалить их публикации из группы. Пользователи и подписки сохранятся. Перед удалением создаётся архив базы и кода. Действие необратимо.', m)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_clear_execute')
@admin_only
def admin_clear_execute(call):
    rows = db.get_requests_filtered(None, limit=100000)
    count = len(rows)
    try:
        from backup import create_backup
        backup_path = create_backup(
            project_root=__import__('pathlib').Path(__file__).resolve().parent,
            db_path=__import__('pathlib').Path(__import__('database').DB_NAME),
            label='before_clear_requests',
        )
    except Exception as exc:
        bot.answer_callback_query(call.id, 'Резервная копия не создана; очистка отменена.', show_alert=True)
        print(f'Backup before request cleanup failed: {exc}', flush=True)
        return
    removed_posts = 0
    failed_posts = 0
    for row in rows:
        deliveries = db.get_publication_messages(row['id'])
        if row.get('group_message_id') and not any(
                d.get('message_id') == row['group_message_id'] for d in deliveries):
            deliveries.append({'chat_id': MASTERS_GROUP_ID, 'message_id': row['group_message_id']})
        for delivery in deliveries:
            try:
                bot.delete_message(delivery['chat_id'], delivery['message_id'])
                removed_posts += 1
            except Exception as exc:
                failed_posts += 1
                print(f'Could not delete published post for request {row["id"]}: {exc}', flush=True)
    db.delete_all_requests()
    safe_edit(
        call,
        '🧹 Заявок удалено: ' + str(count) + '\nПубликаций удалено: ' + str(removed_posts) +
        ('\nПубликаций не удалось удалить: ' + str(failed_posts) if failed_posts else '') +
        '\nРезервная копия: ' + str(backup_path),
        get_main_menu(),
    )
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_broadcast')
@admin_only
def admin_broadcast(call):
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('📢 В группу мастеров (объявления)', callback_data='admin_bc_group'))
    m.add(types.InlineKeyboardButton('👥 Всем пользователям', callback_data='admin_bc_all'))
    m.add(types.InlineKeyboardButton('🛠 Только мастерам', callback_data='admin_bc_masters'))
    m.add(types.InlineKeyboardButton('🆘 Только заказчикам', callback_data='admin_bc_customers'))
    m.add(types.InlineKeyboardButton('◀️ Назад в админку', callback_data='admin_home'))
    m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
    safe_edit(call, '📢 Кому отправить рассылку?', m)

@bot.callback_query_handler(func=lambda c: c.data.startswith('admin_bc_'))
@admin_only
def admin_bc_start(call):
    target = call.data.split('_')[2]
    user_states[call.from_user.id] = {'state': 'admin_waiting_bc', 'target': target}
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton('◀️ Отмена', callback_data='admin_broadcast'))
    safe_edit(call, 'Напишите текст рассылки:', m)

@bot.message_handler(func=lambda m: getattr(m.chat, 'type', 'private') == 'private' and user_states.get(m.from_user.id, {}).get('state') == 'admin_waiting_bc' and bool(getattr(m, 'text', None)))
@admin_only
def admin_bc_send(message):
    uid = message.from_user.id
    target = user_states[uid]['target']
    text = message.text
    role_map = {'all': None, 'masters': 'master', 'customers': 'customer'}
    sent = 0
    failed = 0
    if target == 'group':
        status_msg = bot.send_message(uid, '📤 Публикую объявление в группе мастеров...')
        try:
            bot.send_message(MASTERS_GROUP_ID, '📢 Объявление от администрации:\n\n' + text)
            sent = 1
        except Exception as exc:
            failed = 1
            print(f'Admin announcement post failed: {type(exc).__name__}', flush=True)
        ids = []
    else:
        role = role_map.get(target)
        ids = db.get_user_ids_by_role(role)
        status_msg = bot.send_message(uid, '📤 Рассылка запущена... 0/' + str(len(ids)))
    for user_id in ids:
        try:
            bot.send_message(user_id, '📢 *Сообщение от администрации:*\n\n' + text, parse_mode='Markdown')
            sent += 1
        except:
            try:
                bot.send_message(user_id, '📢 Сообщение от администрации:\n\n' + text)
                sent += 1
            except:
                failed += 1
        if (sent + failed) % 10 == 0:
            try: bot.edit_message_text('📤 Рассылка... ' + str(sent + failed) + '/' + str(len(ids)), uid, status_msg.message_id)
            except: pass
    user_states.pop(uid, None)
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('🏠 Админка', callback_data='admin_home'))
    m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
    bot.edit_message_text('✅ Рассылка завершена!\n📨 Отправлено: ' + str(sent) + '\n❌ Ошибок: ' + str(failed), uid, status_msg.message_id, reply_markup=m)


@bot.callback_query_handler(func=lambda c: c.data.startswith('cancel_and_'))
def cancel_and_redirect(call):
    uid = call.from_user.id
    # Очищаем состояние ожидания текста, чтобы бот не пытался его сохранить
    user_states.pop(uid, None)
    bot.answer_callback_query(call.id, 'Отменено')
    
    target = call.data.replace('cancel_and_', '')
    
    # Маршрутизация в нужное меню
    if target == 'home':
        safe_edit(call, '🏠 Главное меню', get_main_menu())
    elif target == 'need_help':
        need_help(call)
    elif target == 'admin_home':
        admin_home(call)
    elif target == 'my_req_active':
        call.data = 'my_req_active'
        show_req_list(call)
    elif target.startswith('progress_'):
        call.data = target
        progress_req(call)
    elif target == 'admin_users':
        admin_users(call)
    elif target == 'admin_broadcast':
        admin_broadcast(call)
    else:
        safe_edit(call, '🏠 Главное меню', get_main_menu())

# skip_req отключён
# @bot.callback_query_handler(func=lambda c: c.data.startswith('skip_'))
# def skip_req(call):
#     pass

@bot.callback_query_handler(func=lambda c: True)
def catch_all(call):
    bot.answer_callback_query(call.id, '⚠️ Кнопка неактивна')

# ==================== ГЛОБАЛЬНЫЙ БЛОКИРОВЩИК ТЕКСТА ====================
ALLOWED_TEXT_STATES = [
    'waiting_for_text', 'editing_text', 'waiting_for_custom_time',
    'waiting_for_comment', 'waiting_for_cancel_comment',
    'admin_waiting_id', 'admin_waiting_un', 'admin_waiting_bc'
]

@bot.message_handler(content_types=['text'])
def handle_unsolicited_text(message):
    if getattr(message.chat, 'type', 'private') != 'private':
        return
    if message.text.startswith('/'):
        return
    
    uid = message.from_user.id
    state = user_states.get(uid, {}).get('state')
    
    if state not in ALLOWED_TEXT_STATES:
        m = types.InlineKeyboardMarkup(row_width=1)
        m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
        m.add(types.InlineKeyboardButton('ℹ️ Правила использования', callback_data='info'))
        bot.send_message(message.chat.id, '⚠️ Произвольные объявления не принимаются. Используйте кнопки меню; текст можно отправлять только в ответ на запрос бота. Фото, видео и голосовые в боте не обрабатываются. После принятия заявки можно общаться и обмениваться фотографиями напрямую с участником.\n\nДля создания заявки нажмите «🆘 Мне нужна помощь».', reply_markup=m)

@bot.message_handler(content_types=['photo', 'video', 'voice', 'video_note', 'animation', 'document', 'audio', 'sticker', 'contact', 'location', 'venue'])
def ignore_unrequested_media(message):
    # This guard is for the private bot chat; group media must never trigger replies.
    if getattr(message.chat, 'type', 'private') != 'private':
        return
    # Voice and video are deliberately silent; other media are never stored or forwarded.
    if message.content_type in ('voice', 'video', 'video_note', 'animation'):
        return
    state = user_states.get(message.from_user.id, {}).get('state')
    if state in ('waiting_for_text', 'editing_text', 'waiting_for_custom_time', 'waiting_for_comment',
                 'waiting_for_cancel_comment', 'admin_waiting_id', 'admin_waiting_un', 'admin_waiting_bc'):
        bot.send_message(message.chat.id, 'Этот шаг принимает только текст. Фото и файлы не сохраняются и не пересылаются.')
        return
    # No media messages are treated as an application or advertisement.
    bot.send_message(message.chat.id, 'Медиафайлы через бота не принимаются. Используйте кнопки меню; после принятия заявки фото можно отправить собеседнику напрямую.')


def configure_telegram_menu():
    try:
        bot.set_my_commands([
            types.BotCommand('start', 'Открыть бота'),
            types.BotCommand('menu', 'Главное меню'),
        ])
        if hasattr(types, 'BotCommandScopeChat'):
            bot.set_my_commands(
                [types.BotCommand('start', 'Открыть бота'),
                 types.BotCommand('menu', 'Главное меню'),
                 types.BotCommand('admin', 'Админ-панель')],
                scope=types.BotCommandScopeChat(chat_id=ADMIN_ID),
            )
        if hasattr(types, 'MenuButtonCommands'):
            bot.set_chat_menu_button(menu_button=types.MenuButtonCommands())
    except Exception as exc:
        print(f'Telegram menu configuration warning: {type(exc).__name__}', flush=True)


if __name__ == "__main__":
    configure_telegram_menu()
    ensure_category_topics()
    print("🚀 Бот запущен!", flush=True)
    bot.infinity_polling()
