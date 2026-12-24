from instance_guard import acquire_bot_lock
acquire_bot_lock()
import os, random, telebot
from telebot import types
from dotenv import load_dotenv
from database import Database
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
try:
    import requests
    _old = requests.Session.merge_environment_settings
    def _new(self, url, proxies, stream, verify, cert):
        s = _old(self, url, proxies, stream, verify, cert)
        s['verify'] = False
        return s
    requests.Session.merge_environment_settings = _new
except Exception: pass

load_dotenv(os.path.expanduser('~/.env'))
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
    'it': {'name': '💡 IT', 'sub': ['Сайты', 'Боты', 'Настройка ПК', 'Wi-Fi/сети']},
    'kids': {'name': '👶 Дети', 'sub': ['Няня', 'Тренер', 'Репетитор']},
    'flora': {'name': '🌿 Растения/Животные', 'sub': ['Выгул', 'Передержка', 'Груминг', 'Полив', 'Уход за садом']},
    'other': {'name': '❓ Другое', 'sub': ['Разное']}
}
def deliver_request_to_category(request_id, request, notice=None):
    category = request.get('category')
    recipients = db.get_masters_for_category(category)
    requester_id = request.get('user_id')
    if requester_id is not None:
        recipients = [master_id for master_id in recipients if int(master_id) != int(requester_id)]
    cat_name = CATEGORIES.get(category, {}).get('name', category or 'Без категории')
    prefix = (notice + '\n') if notice else '🆕 Новая заявка'
    text = (prefix + ' №' + str(request_id) + '\n📂 ' + str(cat_name) + ' · ' +
            str(request.get('subcategory') or '') + '\n⏰ ' + str(request.get('timing') or 'Не указано') +
            '\n📝 ' + str(request.get('text') or '') +
            '\n\n🔒 Контакт заказчика будет показан только после принятия заявки.')
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton('✅ Принять заявку', callback_data='accept_' + str(request_id)))
    delivered = []
    for master_id in recipients:
        current = db.get_request(request_id)
        if not current or current.get('status') != 'new':
            break  # Another eligible subscriber may already have accepted it.
        try:
            sent = bot.send_message(master_id, text, reply_markup=markup)
            delivered.append({'chat_id': master_id, 'message_id': sent.message_id})
            db.save_publication_messages(request_id, delivered)
            current = db.get_request(request_id)
            if not current or current.get('status') != 'new':
                try:
                    bot.edit_message_text('✅ Заявка №' + str(request_id) + ' уже принята другим исполнителем.',
                                          master_id, sent.message_id)
                except Exception:
                    pass
                break
        except Exception as exc:
            print(f'Category delivery failed: request={request_id}, master={master_id}, error={exc}')
    return delivered


def close_published_request_copies(request_id, text):
    for delivery in db.get_publication_messages(request_id):
        try:
            bot.edit_message_text(text, delivery['chat_id'], delivery['message_id'])
        except Exception as exc:
            print(f'Could not update request copy {delivery}: {exc}')


STATUS_EMOJI = {'new': '🆕', 'accepted': '✅', 'in_progress': '⚙️', 'done': '✔️', 'cancelled': '❌', 'archived': '📦'}
SPAM_WORDS = ['заработок', 'крипто', 'инвестиции', 'казино', 'бесплатно', 'акция']
captcha_answers = {}
user_states = {}
MAIN_MENU_BUTTON = '🏠 Главное меню'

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
    m.add(types.InlineKeyboardButton('🛠️ Я могу помочь', callback_data='master_settings'))
    m.add(types.InlineKeyboardButton('📋 Мои заявки', callback_data='my_requests_menu'))
    m.add(types.InlineKeyboardButton('ℹ️ Инфо', callback_data='info'))
    return m

def get_master_settings_menu(user):
    m = types.InlineKeyboardMarkup(row_width=1)
    if user and user['role'] == 'master':
        m.add(types.InlineKeyboardButton('⚙️ Изменить категории', callback_data='edit_cats'))
        m.add(types.InlineKeyboardButton('🚫 Отписаться от мастеров', callback_data='unsubscribe_master'))
    else:
        m.add(types.InlineKeyboardButton('🚀 Стать мастером', callback_data='edit_cats'))
    m.add(types.InlineKeyboardButton('🆘 Мне нужна помощь', callback_data='need_help'))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='home'))
    return m

@bot.message_handler(commands=['start'])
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
        db.verify_user(uid)
        if not db.get_user(uid): db.save_user(uid, call.from_user.username or call.from_user.first_name, 'customer', [])
        safe_edit(call, '✅ Проверка пройдена!')
        send_home_screen(call.message.chat.id, 'Добро пожаловать! Выберите, что нужно сделать:')
        del captcha_answers[uid]
    else:
        captcha_answers[uid]['attempts'] += 1
        if captcha_answers[uid]['attempts'] >= 3:
            bot.send_message(call.message.chat.id, 'Много ошибок, попробуйте позже'); del captcha_answers[uid]
        else: bot.send_message(call.message.chat.id, 'Неверно, ещё раз')
    bot.answer_callback_query(call.id)

@bot.message_handler(commands=['menu'])
def cmd_menu(message):
    send_home_screen(message.chat.id)


@bot.message_handler(func=lambda message: (message.text or '').strip() == MAIN_MENU_BUTTON)
def persistent_menu_button(message):
    send_home_screen(message.chat.id)


@bot.callback_query_handler(func=lambda c: c.data == 'home')
def process_home(call):
    user_states.pop(call.from_user.id, None)
    safe_edit(call, '🏠 Главное меню', get_main_menu())
    bot.answer_callback_query(call.id)
@bot.callback_query_handler(func=lambda c: c.data == 'info')
def show_info(call):
    t = '🏘️ Сервис взаимопомощи соседей.\n\n1️⃣ Создайте заявку\n2️⃣ Мастера увидят её в группе\n3️⃣ Первый откликнувшийся получает ваш контакт\n4️⃣ Оцените работу после выполнения\n\n⚠️ Максимум 3 активные заявки.'
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='home'))
    safe_edit(call, t, m)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data == 'need_help')
def need_help(call):
    user_states[call.from_user.id] = {'state': 'waiting_for_category'}
    m = types.InlineKeyboardMarkup(row_width=1)
    for k, v in CATEGORIES.items(): m.add(types.InlineKeyboardButton(v['name'], callback_data='cat_' + k))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='home'))
    safe_edit(call, '📝 Выберите категорию:', m)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith('cat_'))
def pick_cat(call):
    uid = call.from_user.id
    if user_states.get(uid, {}).get('state') != 'waiting_for_category':
        bot.answer_callback_query(call.id); return
    cat = call.data.split('_', 1)[1]
    subs = CATEGORIES[cat]['sub']
    if not subs:
        user_states[uid] = {'state': 'waiting_for_text', 'category': cat, 'subcategory': 'Другое'}
        m = types.InlineKeyboardMarkup(row_width=2)
        m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='cancel_and_need_help'),
              types.InlineKeyboardButton('🏠 Главное', callback_data='cancel_and_home'))
        safe_edit(call, '📝 Опишите задачу (до 300 символов):\nКатегория: ' + CATEGORIES[cat]['name'], m)
    else:
        user_states[uid] = {'state': 'waiting_for_subcategory', 'category': cat}
        m = types.InlineKeyboardMarkup(row_width=1)
        for s in subs: m.add(types.InlineKeyboardButton(s, callback_data='sub_' + cat + '_' + s))
        m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='need_help'))
        safe_edit(call, '📝 ' + CATEGORIES[cat]['name'] + '\nВыберите подкатегорию:', m)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith('sub_'))
def pick_sub(call):
    uid = call.from_user.id
    if user_states.get(uid, {}).get('state') != 'waiting_for_subcategory':
        bot.answer_callback_query(call.id); return
    parts = call.data.split('_', 2)
    user_states[uid] = {'state': 'waiting_for_text', 'category': parts[1], 'subcategory': parts[2]}
    m = types.InlineKeyboardMarkup(row_width=2)
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='cancel_and_need_help'),
          types.InlineKeyboardButton('🏠 Главное', callback_data='cancel_and_home'))
    safe_edit(call, '📝 Опишите задачу (до 300 символов):\n' + CATEGORIES[parts[1]]['name'] + ' - ' + parts[2], m)
    bot.answer_callback_query(call.id)

@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get('state') == 'waiting_for_text')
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
    user_states[call.from_user.id] = {'state': 'waiting_for_text'}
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

@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get('state') == 'waiting_for_custom_time')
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
            bot.send_message(ADMIN_ID, f'⚠️ Заявка №{rid} не доставлена: нет доступных подписчиков категории {state["category"]}.')
        except Exception:
            pass
        bot.send_message(call.message.chat.id,
            '⚠️ Заявка сохранена, но сейчас её не удалось доставить подписчикам этой категории.\n'
            'В общую группу она не публиковалась. Попробуйте позже или свяжитесь с администратором.')
    else:
        bot.send_message(call.message.chat.id,
            '✅ Заявка №' + str(rid) + ' отправлена исполнителям категории «' + cat_name + '».\n'
            'Её получили ' + str(len(delivered)) + ' подписчик(а/ов). В общей группе заявка не публикуется.',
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
    for k, v in CATEGORIES.items():
        label = '✅ ' + v['name'] if k in selected else '⭕ ' + v['name']
        m.add(types.InlineKeyboardButton(label, callback_data='toggle_' + k))
    m.add(types.InlineKeyboardButton('✔️ Готово', callback_data='finish_cats'))
    if selected: m.add(types.InlineKeyboardButton('🔄 Сбросить', callback_data='reset_cats'))
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='master_settings'))
    names = ', '.join(CATEGORIES[c]['name'] for c in selected) if selected else 'ничего'
    t = '🛠️ Выберите категории:\nВыбрано: ' + names
    try: bot.edit_message_text(t, message.chat.id, message.message_id, reply_markup=m)
    except: bot.send_message(message.chat.id, t, reply_markup=m)

@bot.callback_query_handler(func=lambda c: c.data.startswith('toggle_'))
def toggle_cat(call):
    uid = call.from_user.id
    if user_states.get(uid, {}).get('state') != 'waiting_for_categories':
        bot.answer_callback_query(call.id); return
    cat = call.data.split('_', 1)[1]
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
        bot.send_message(uid, '🎉 Подписка настроена! Новые заявки выбранных категорий будут приходить сюда, в личный чат с ботом.\n\nГруппа исполнителей — для общения; вступать в неё для получения заявок не нужно:', reply_markup=m_invite)
    
    safe_edit(call, '✅ Вы зарегистрированы как мастер!', get_main_menu())
    user_states.pop(uid, None)
    bot.answer_callback_query(call.id)

@bot.callback_query_handler(func=lambda c: c.data.startswith('accept_'))
def accept_req(call):
    rid = int(call.data.split('_')[1])
    mid = call.from_user.id
    mun = call.from_user.username or call.from_user.first_name
    active = sum(1 for r in db.get_requests_by_master(mid) if r['status'] in ['accepted', 'in_progress'])
    if active >= 3:
        bot.answer_callback_query(call.id, '⚠️ Лимит 3 активных заказа!')
        m = types.InlineKeyboardMarkup(row_width=1)
        m.add(types.InlineKeyboardButton('📋 Мои заявки', callback_data='my_requests_menu'))
        m.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
        bot.send_message(call.message.chat.id, 'У вас уже 3 активных заказа. Завершите один из них, чтобы принять новый.', reply_markup=m)
        return
    req = db.get_request(rid)
    if not req or req['status'] != 'new':
        bot.answer_callback_query(call.id, 'Заявка уже недоступна'); return
    if not db.accept_request_for_master(rid, mid, mun):
        bot.answer_callback_query(call.id, 'Заявка уже принята или ваша подписка не подходит.', show_alert=True)
        return
    accepted_text = ('✅ Заявка №' + str(rid) + ' уже принята исполнителем @' + mun +
                     '.\nНовые заявки этой категории будут приходить отдельным сообщением.')
    for delivery in db.get_publication_messages(rid):
        try:
            bot.edit_message_text(accepted_text, delivery['chat_id'], delivery['message_id'])
        except Exception as exc:
            print(f'Could not update delivered request copy {delivery}: {exc}')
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
    try: bot.edit_message_text('✅ Заказ №' + str(rid) + ' принят ' + mun, call.message.chat.id, call.message.message_id, reply_markup=None)
    except: pass
    bot.answer_callback_query(call.id, 'Заказ принят!')

@bot.callback_query_handler(func=lambda c: c.data.startswith('progress_'))
def progress_req(call):
    rid = int(call.data.split('_')[1])
    db.update_request_status(rid, 'in_progress')
    req = db.get_request(rid)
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
    db.update_request_status(rid, 'done')
    req = db.get_request(rid)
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
    user_states[call.from_user.id] = {'state': 'waiting_for_comment', 'rid': rid}
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton('◀️ Назад', callback_data='progress_' + str(rid)))
    safe_edit(call, '⚠️ Напишите причину отказа:', m)
    bot.answer_callback_query(call.id)

@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get('state') == 'waiting_for_comment')
def get_cancel_comment(message):
    uid = message.from_user.id
    rid = user_states[uid]['rid']
    req = db.get_request(rid)
    mun = message.from_user.username or message.from_user.first_name
    cn = CATEGORIES.get(req['category'], {}).get('name', req['category'])
    db.update_request_status(rid, 'new', None, None)
    delivered = deliver_request_to_category(
        rid, req, notice='🔄 Заявка снова доступна после отказа исполнителя'
    )
    if not delivered and db.get_request(rid).get('status') == 'new':
        db.update_request_status(rid, 'publication_failed', None, None)
    try:
        m_nav = types.InlineKeyboardMarkup(row_width=1)
        m_nav.add(types.InlineKeyboardButton('📋 Мои заказы', callback_data='my_requests_menu'))
        m_nav.add(types.InlineKeyboardButton('🏠 Главная', callback_data='home'))
        bot.send_message(req['user_id'], '⚠️ Мастер отказался от заявки №' + str(rid) + '. Она снова в поиске.', reply_markup=m_nav)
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

@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get('state') == 'waiting_for_cancel_comment')
def get_cancel_comment_customer(message):
    uid = message.from_user.id
    rid = user_states[uid]['rid']
    req = db.get_request(rid)
    db.update_request_status(rid, 'cancelled', None, None)
    close_published_request_copies(rid, '❌ Заявка №' + str(rid) + ' отменена заказчиком.')
    # Для исторических заявок с прежней групповой публикацией также обновляем старый пост.
    if req.get('group_message_id'):
        try:
            cat_name = CATEGORIES.get(req['category'], {}).get('name', req['category'])
            cancel_text = '❌ Заявка №' + str(rid) + ' ОТМЕНЕНА ЗАКАЗЧИКОМ\n📂 ' + cat_name + '\n📝 ' + req['text'] + '\n⚠️ Причина: ' + message.text
            bot.edit_message_text(cancel_text, MASTERS_GROUP_ID, req['group_message_id'])
        except Exception as e: print('Edit group msg err:', e)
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

@bot.callback_query_handler(func=lambda c: c.data.startswith('do_cancel_'))
def do_cancel(call):
    rid = int(call.data.split('_')[2])
    req = db.get_request(rid)
    db.update_request_status(rid, 'cancelled', None, None)
    close_published_request_copies(rid, '❌ Заявка №' + str(rid) + ' отменена.')
    # Для исторических заявок с прежней групповой публикацией также обновляем старый пост.
    if req.get('group_message_id'):
        try:
            cat_name = CATEGORIES.get(req['category'], {}).get('name', req['category'])
            cancel_text = '❌ Заявка №' + str(rid) + ' ОТМЕНЕНА ЗАКАЗЧИКОМ\n📂 ' + cat_name + '\n📝 ' + req['text'] + '\n⚠️ Причина: ' + message.text
            bot.edit_message_text(cancel_text, MASTERS_GROUP_ID, req['group_message_id'])
        except Exception as e: print('Edit group msg err:', e)
    if req.get('master_id'):
        try: bot.send_message(req['master_id'], '⚠️ Заказчик отменил заявку №' + str(rid))
        except: pass
    safe_edit(call, '❌ Заявка №' + str(rid) + ' отменена.', get_main_menu())
    bot.answer_callback_query(call.id)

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

@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get('state') == 'editing_text')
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
    
    # Редактируем сообщение в группе (если есть group_message_id)
    if req.get('group_message_id'):
        try:
            import json
            cat_name = CATEGORIES.get(req['category'], {}).get('name', req['category'])
            
            # Формируем новый текст с ИСХОДНЫМ текстом + историей редакций
            new_text = '🆕 Заявка N' + str(rid) + '\n📂 ' + cat_name + ' (' + req['subcategory'] + ')\n⏰ ' + req.get('timing', 'Не указано') + '\n📝 ' + req['text']
            
            # Добавляем историю редакций (включая текущую)
            new_text += '\n\n✏️ Редакция (' + timestamp + '):\n' + message.text
            
            # Формируем кнопки
            m = types.InlineKeyboardMarkup()
            if req['status'] == 'new':
                m.add(types.InlineKeyboardButton('✅ Принять', callback_data='accept_' + str(rid)))
            
            bot.edit_message_text(new_text, MASTERS_GROUP_ID, req['group_message_id'], reply_markup=m)
        except Exception as e: print('Edit group msg err:', e)
    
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
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('📊 Статистика', callback_data='admin_stats'))
    m.add(types.InlineKeyboardButton('👥 Пользователи', callback_data='admin_users'))
    m.add(types.InlineKeyboardButton('📋 Заявки', callback_data='admin_requests'))
    m.add(types.InlineKeyboardButton('📢 Рассылки', callback_data='admin_broadcast'))
    bot.send_message(message.chat.id, '🔐 Панель администратора', reply_markup=m)

@bot.callback_query_handler(func=lambda c: c.data == 'admin_home')
@admin_only
def admin_home(call):
    m = types.InlineKeyboardMarkup(row_width=1)
    m.add(types.InlineKeyboardButton('📊 Статистика', callback_data='admin_stats'))
    m.add(types.InlineKeyboardButton('👥 Пользователи', callback_data='admin_users'))
    m.add(types.InlineKeyboardButton('📋 Заявки', callback_data='admin_requests'))
    m.add(types.InlineKeyboardButton('📢 Рассылки', callback_data='admin_broadcast'))
    safe_edit(call, '🔐 Панель администратора', m)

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

@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get('state') == 'admin_waiting_id')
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

@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get('state') == 'admin_waiting_un')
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

@bot.callback_query_handler(func=lambda c: c.data == 'admin_broadcast')
@admin_only
def admin_broadcast(call):
    m = types.InlineKeyboardMarkup(row_width=1)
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

@bot.message_handler(func=lambda m: user_states.get(m.from_user.id, {}).get('state') == 'admin_waiting_bc')
@admin_only
def admin_bc_send(message):
    uid = message.from_user.id
    target = user_states[uid]['target']
    text = message.text
    role_map = {'all': None, 'masters': 'master', 'customers': 'customer'}
    role = role_map.get(target)
    ids = db.get_user_ids_by_role(role)
    sent = 0
    failed = 0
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
    'waiting_for_contact', 'waiting_for_comment', 'waiting_for_cancel_comment',
    'admin_waiting_id', 'admin_waiting_un', 'admin_waiting_bc'
]

@bot.message_handler(content_types=['text'])
def handle_unsolicited_text(message):
    if message.text.startswith('/'):
        return
    
    uid = message.from_user.id
    state = user_states.get(uid, {}).get('state')
    
    if state not in ALLOWED_TEXT_STATES:
        m = types.InlineKeyboardMarkup(row_width=1)
        m.add(types.InlineKeyboardButton('🏠 Главное меню', callback_data='home'))
        bot.send_message(message.chat.id, '⚠️ Пожалуйста, используйте кнопки меню.\nДля создания заявки нажмите «🆘 Мне нужна помощь».', reply_markup=m)

def configure_telegram_menu():
    try:
        bot.set_my_commands([
            types.BotCommand('start', 'Открыть бота'),
            types.BotCommand('menu', 'Главное меню'),
            types.BotCommand('admin', 'Админ-панель'),
        ])
        if hasattr(types, 'MenuButtonCommands'):
            bot.set_chat_menu_button(menu_button=types.MenuButtonCommands())
    except Exception as exc:
        print(f'Telegram menu configuration warning: {exc}', flush=True)


if __name__ == "__main__":
    configure_telegram_menu()
    print("🚀 Бот запущен!", flush=True)
    bot.infinity_polling()
