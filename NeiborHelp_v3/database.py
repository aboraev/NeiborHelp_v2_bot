import json
import os
import sqlite3

DB_NAME = os.path.expanduser(os.getenv("NEIGHBORS_BOT_DB", "~/neighbors_bot.db"))


def get_conn():
    conn = sqlite3.connect(DB_NAME, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_columns(cursor, table, columns):
    """Add missing columns without dropping or rewriting existing user data."""
    cursor.execute(f"PRAGMA table_info({table})")
    existing = {row["name"] for row in cursor.fetchall()}
    for name, declaration in columns.items():
        if name not in existing:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def init_db():
    """Create the current schema and safely migrate older SQLite databases."""
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER UNIQUE,
            username TEXT,
            role TEXT DEFAULT 'customer',
            categories TEXT,
            rating REAL DEFAULT 0.0,
            rating_count INTEGER DEFAULT 0,
            is_verified INTEGER DEFAULT 0,
            is_banned INTEGER DEFAULT 0
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            username TEXT,
            text TEXT,
            category TEXT,
            subcategory TEXT,
            status TEXT DEFAULT 'new',
            master_id INTEGER,
            master_username TEXT,
            timing TEXT,
            contact TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            group_message_id INTEGER,
            edit_history TEXT DEFAULT '[]'
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS category_topics (
            category TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, thread_id INTEGER NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS category_catalog (
            category_key TEXT PRIMARY KEY, name TEXT NOT NULL,
            subcategories TEXT NOT NULL, sort_order INTEGER NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1
        )""")
        _ensure_columns(c, 'category_catalog', {'draft': 'INTEGER NOT NULL DEFAULT 0'})
        c.execute("""CREATE TABLE IF NOT EXISTS category_announcements (
            id INTEGER PRIMARY KEY AUTOINCREMENT, category_key TEXT NOT NULL, body TEXT NOT NULL
        )""")
        # Some deployed databases predate these fields. Keep all existing data and
        # add each missing column to the table where the application reads it.
        _ensure_columns(c, "users", {
            "username": "TEXT", "role": "TEXT DEFAULT 'customer'",
            "categories": "TEXT", "rating": "REAL DEFAULT 0.0",
            "rating_count": "INTEGER DEFAULT 0", "is_verified": "INTEGER DEFAULT 0",
            "is_banned": "INTEGER DEFAULT 0",
        })
        _ensure_columns(c, "requests", {
            "username": "TEXT", "text": "TEXT", "category": "TEXT",
            "subcategory": "TEXT", "status": "TEXT DEFAULT 'new'",
            "master_id": "INTEGER", "master_username": "TEXT", "timing": "TEXT",
            "contact": "TEXT", "created_at": "TIMESTAMP",
            "group_message_id": "INTEGER",
            "edit_history": "TEXT DEFAULT '[]'",
            "publication_messages": "TEXT DEFAULT '[]'",
            "last_refusal_reason": "TEXT",
        })
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def seed_and_load_categories(defaults):
    """Insert missing built-in categories without overwriting administrator edits."""
    conn = get_conn()
    try:
        conn.execute('BEGIN IMMEDIATE')
        for order, (key, value) in enumerate(defaults.items()):
            conn.execute(
                'INSERT OR IGNORE INTO category_catalog '
                '(category_key, name, subcategories, sort_order) VALUES (?, ?, ?, ?)',
                (key, value['name'], json.dumps(value['sub'], ensure_ascii=False), order))
        rows = conn.execute('SELECT category_key, name, subcategories, enabled, draft '
                            'FROM category_catalog ORDER BY sort_order, category_key').fetchall()
        result = {}
        for row in rows:
            subs = json.loads(row['subcategories'])
            if not isinstance(subs, list) or any(not isinstance(x, str) for x in subs):
                raise ValueError('Некорректный список подкатегорий: ' + row['category_key'])
            result[row['category_key']] = {'name': row['name'], 'sub': subs,
                                           'enabled': bool(row['enabled']), 'draft': bool(row['draft'])}
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_catalog_category(key, name, subcategories):
    """Create a disabled draft; publication and activation are separate steps."""
    import re
    if not isinstance(key, str) or not re.fullmatch(r'[a-z][a-z0-9]{0,19}', key):
        raise ValueError('Ключ: латинская буква, затем до 19 строчных букв или цифр')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValueError('Название категории должно содержать от 1 до 100 символов')
    if (not isinstance(subcategories, list) or len(subcategories) > 40 or
        any(not isinstance(x, str) or not 1 <= len(x.strip()) <= 60 for x in subcategories)):
        raise ValueError('Некорректный список подкатегорий')
    cleaned = [x.strip() for x in subcategories]
    if len({x.casefold() for x in cleaned}) != len(cleaned):
        raise ValueError('Названия подкатегорий повторяются')
    conn = get_conn()
    try:
        conn.execute('BEGIN IMMEDIATE')
        next_order = conn.execute('SELECT COALESCE(MAX(sort_order), -1) + 1 FROM category_catalog').fetchone()[0]
        conn.execute('INSERT INTO category_catalog (category_key, name, subcategories, sort_order, enabled, draft) VALUES (?, ?, ?, ?, 0, 1)',
                     (key, name.strip(), json.dumps(cleaned, ensure_ascii=False), next_order))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_catalog_category(key, *, name=None, subcategories=None, enabled=None, opened=False, announcement=None):
    """Update an existing category atomically while keeping its stable key."""
    changes, values = [], []
    if name is not None:
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
            raise ValueError('Название категории должно содержать от 1 до 100 символов')
        changes.append('name=?'); values.append(name.strip())
    if subcategories is not None:
        if (not isinstance(subcategories, list) or len(subcategories) > 40 or
                any(not isinstance(x, str) or not 1 <= len(x.strip()) <= 60 for x in subcategories)):
            raise ValueError('Некорректный список подкатегорий')
        cleaned = [x.strip() for x in subcategories]
        if len({x.casefold() for x in cleaned}) != len(cleaned):
            raise ValueError('Названия подкатегорий повторяются')
        changes.append('subcategories=?'); values.append(json.dumps(cleaned, ensure_ascii=False))
    if enabled is not None:
        if not isinstance(enabled, bool):
            raise ValueError('Ожидается логический признак активности')
        changes.append('enabled=?'); values.append(int(enabled))
    if opened:
        changes.append('draft=0')
    if not changes:
        raise ValueError('Нет изменений')
    conn = get_conn()
    try:
        result = conn.execute('UPDATE category_catalog SET ' + ', '.join(changes) +
                              ' WHERE category_key=?', (*values, key))
        if result.rowcount != 1:
            raise ValueError('Категория не найдена')
        if announcement:
            conn.execute('INSERT INTO category_announcements (category_key, body) VALUES (?, ?)',
                         (key, announcement))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def catalog_announcements(key):
    conn = get_conn()
    try:
        return conn.execute('SELECT id, body FROM category_announcements WHERE category_key=? ORDER BY id',
                            (key,)).fetchall()
    finally:
        conn.close()


def mark_catalog_announcement_sent(message_key):
    conn = get_conn()
    try:
        conn.execute('DELETE FROM category_announcements WHERE id=?', (message_key,))
        conn.commit()
    finally:
        conn.close()


def _get_user(uid):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('SELECT * FROM users WHERE user_id = ?', (uid,))
        res = c.fetchone()
        if res:
            res = dict(res)
            if res.get('categories'):
                try: res['categories'] = json.loads(res['categories'])
                except: res['categories'] = []
            return res
        return None
    finally: conn.close()

def _save_user(uid, un, role, cats):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('INSERT OR REPLACE INTO users (user_id, username, role, categories) VALUES (?, ?, ?, ?)',
                  (uid, un, role, json.dumps(cats) if cats else '[]'))
        conn.commit()
    finally: conn.close()

def _verify_user(uid):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('UPDATE users SET is_verified = 1 WHERE user_id = ?', (uid,))
        conn.commit()
    finally: conn.close()

def _save_request(uid, un, text, cat, sub, timing=None, contact=None):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('''INSERT INTO requests (user_id, username, text, category, subcategory, status, timing, contact)
                     VALUES (?, ?, ?, ?, ?, 'new', ?, ?)''', (uid, un, text, cat, sub, timing, contact))
        rid = c.lastrowid; conn.commit(); return rid
    finally: conn.close()

def _get_category_topic(category, chat_id):
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT thread_id FROM category_topics WHERE category=? AND chat_id=?",
            (category, chat_id),
        ).fetchone()
        return int(row[0]) if row else None
    finally:
        conn.close()

def _save_category_topic(category, chat_id, thread_id):
    conn = get_conn()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO category_topics(category,chat_id,thread_id) VALUES(?,?,?)",
            (category, chat_id, thread_id),
        )
        conn.commit()
    finally:
        conn.close()

def _reopen_after_master_refusal(request_id, master_id, reason):
    conn = get_conn()
    try:
        result = conn.execute("""UPDATE requests SET status='new', master_id=NULL,
            master_username=NULL, last_refusal_reason=?
            WHERE id=? AND master_id=? AND status IN ('accepted','in_progress')""",
            (reason, request_id, master_id))
        conn.commit()
        return result.rowcount == 1
    finally:
        conn.close()

def _delete_all_requests():
    """Delete request records only; preserve users, subscriptions and ID sequence."""
    conn = get_conn()
    try:
        conn.execute("DELETE FROM requests")
        conn.commit()
    finally:
        conn.close()

def _get_active_requests_for_admin():
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM requests WHERE status IN ('new','accepted','in_progress') ORDER BY id"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()

def _archive_active_requests():
    """Archive open/accepted requests without deleting their history."""
    conn = get_conn()
    try:
        cur = conn.execute(
            "UPDATE requests SET status='archived' WHERE status IN ('new','accepted','in_progress')"
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()

def _get_request(rid):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('SELECT * FROM requests WHERE id = ?', (rid,))
        res = c.fetchone(); return dict(res) if res else None
    finally: conn.close()

def _get_reqs_by_user(uid):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('SELECT * FROM requests WHERE user_id = ? ORDER BY id DESC', (uid,))
        return [dict(r) for r in c.fetchall()]
    finally: conn.close()

def _get_reqs_by_master(mid):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('SELECT * FROM requests WHERE master_id = ? ORDER BY id DESC', (mid,))
        return [dict(r) for r in c.fetchall()]
    finally: conn.close()

def _update_status(rid, status, mid=None, mun=None):
    conn = get_conn()
    try:
        c = conn.cursor()
        if mid is not None and mun is not None:
            c.execute('UPDATE requests SET status=?, master_id=?, master_username=? WHERE id=?', (status, mid, mun, rid))
        elif mid is not None:
            c.execute('UPDATE requests SET status=?, master_id=? WHERE id=?', (status, mid, rid))
        else:
            # Status changes must not erase which master is performing the request.
            c.execute('UPDATE requests SET status=? WHERE id=?', (status, rid))
        conn.commit()
    finally: conn.close()

def _update_group_message_id(rid, msg_id):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('UPDATE requests SET group_message_id=? WHERE id=?', (msg_id, rid))
        conn.commit()
    finally: conn.close()

def _update_text(rid, text):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('UPDATE requests SET text=? WHERE id=?', (text, rid))
        conn.commit()
    finally: conn.close()

def _add_edit_history(rid, text, timestamp):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('SELECT edit_history FROM requests WHERE id=?', (rid,))
        res = c.fetchone()
        history = res[0] if res and res[0] else '[]'
        import json
        hist_list = json.loads(history)
        hist_list.append({'text': text, 'timestamp': timestamp})
        c.execute('UPDATE requests SET edit_history=? WHERE id=?', (json.dumps(hist_list, ensure_ascii=False), rid))
        conn.commit()
    finally: conn.close()

def _update_rating(mid, rating):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('SELECT rating, rating_count FROM users WHERE user_id=?', (mid,))
        res = c.fetchone()
        if res:
            cr = res['rating'] or 0.0; cnt = res['rating_count'] or 0
            nr = ((cr * cnt) + rating) / (cnt + 1)
            c.execute('UPDATE users SET rating=?, rating_count=? WHERE user_id=?', (nr, cnt + 1, mid))
            conn.commit()
    finally: conn.close()

def _unsub_master(uid):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET categories='[]', role='customer' WHERE user_id=?", (uid,))
        conn.commit()
    finally: conn.close()

def _archive_old():
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute("UPDATE requests SET status='archived' WHERE status='new' AND created_at < datetime('now','-3 days')")
        conn.commit()
    finally: conn.close()

def _get_stats():
    conn = get_conn()
    try:
        c = conn.cursor()
        stats = {}
        c.execute('SELECT COUNT(*) FROM users'); stats['total_users'] = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM users WHERE role='master'"); stats['masters'] = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM users WHERE role='customer'"); stats['customers'] = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM users WHERE is_banned=1"); stats['banned'] = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM requests WHERE status='new'"); stats['req_new'] = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM requests WHERE status='accepted'"); stats['req_accepted'] = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM requests WHERE status='in_progress'"); stats['req_in_progress'] = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM requests WHERE status='done'"); stats['req_done'] = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM requests WHERE status='cancelled'"); stats['req_cancelled'] = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM requests"); stats['req_total'] = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM requests WHERE DATE(created_at)=DATE('now')"); stats['req_today'] = c.fetchone()[0]
        return stats
    finally: conn.close()

def _get_user_by_username(username):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('SELECT * FROM users WHERE username=?', (username,))
        res = c.fetchone()
        return dict(res) if res else None
    finally: conn.close()

def _ban_user(uid):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('UPDATE users SET is_banned=1 WHERE user_id=?', (uid,))
        conn.commit()
    finally: conn.close()

def _unban_user(uid):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('UPDATE users SET is_banned=0 WHERE user_id=?', (uid,))
        conn.commit()
    finally: conn.close()

def _change_role(uid, role):
    conn = get_conn()
    try:
        c = conn.cursor()
        c.execute('UPDATE users SET role=? WHERE user_id=?', (role, uid))
        conn.commit()
    finally: conn.close()

def _get_requests_filtered(status=None, limit=20):
    conn = get_conn()
    try:
        c = conn.cursor()
        if status:
            c.execute('SELECT * FROM requests WHERE status=? ORDER BY id DESC LIMIT ?', (status, limit))
        else:
            c.execute('SELECT * FROM requests ORDER BY id DESC LIMIT ?', (limit,))
        return [dict(r) for r in c.fetchall()]
    finally: conn.close()

def _get_user_ids_by_role(role=None):
    conn = get_conn()
    try:
        c = conn.cursor()
        if role:
            c.execute('SELECT user_id FROM users WHERE role=? AND is_banned=0', (role,))
        else:
            c.execute('SELECT user_id FROM users WHERE is_banned=0')
        return [r[0] for r in c.fetchall()]
    finally: conn.close()

def _get_masters_for_category(category):
    """Return only active, non-banned masters explicitly subscribed to category."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT user_id, categories FROM users WHERE role='master' AND COALESCE(is_banned, 0)=0"
        ).fetchall()
        recipients = []
        for row in rows:
            try:
                categories = json.loads(row["categories"] or "[]")
            except (TypeError, ValueError):
                categories = []
            if isinstance(categories, list) and category in categories:
                recipients.append(int(row["user_id"]))
        return recipients
    finally:
        conn.close()


def _save_publication_messages(request_id, messages):
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE requests SET publication_messages=? WHERE id=?",
            (json.dumps(messages, ensure_ascii=False), request_id),
        )
        conn.commit()
    finally:
        conn.close()


def _get_publication_messages(request_id):
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT publication_messages FROM requests WHERE id=?", (request_id,)
        ).fetchone()
        if not row or not row[0]:
            return []
        try:
            value = json.loads(row[0])
            return value if isinstance(value, list) else []
        except (TypeError, ValueError):
            return []
    finally:
        conn.close()


def _accept_request_for_master(request_id, master_id, master_username):
    """Atomically accept only if this active master subscribed to the request category."""
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        request = conn.execute(
            "SELECT category, status, user_id FROM requests WHERE id=?", (request_id,)
        ).fetchone()
        master = conn.execute(
            "SELECT role, categories, COALESCE(is_banned, 0) AS is_banned FROM users WHERE user_id=?",
            (master_id,),
        ).fetchone()
        if not request or request["status"] != "new" or not master:
            conn.rollback()
            return False
        try:
            categories = json.loads(master["categories"] or "[]")
        except (TypeError, ValueError):
            categories = []
        if (master["role"] != "master" or master["is_banned"] or
                not isinstance(categories, list) or request["category"] not in categories):
            conn.rollback()
            return False
        cursor = conn.execute(
            "UPDATE requests SET status='accepted', master_id=?, master_username=? WHERE id=? AND status='new'",
            (master_id, master_username, request_id),
        )
        conn.commit()
        return cursor.rowcount == 1
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


class Database:
    def __init__(self): init_db()
    def get_stats(self): return _get_stats()
    def get_user_by_username(self, username): return _get_user_by_username(username)
    def ban_user(self, uid): _ban_user(uid)
    def unban_user(self, uid): _unban_user(uid)
    def change_role(self, uid, role): _change_role(uid, role)
    def get_requests_filtered(self, status=None, limit=20): return _get_requests_filtered(status, limit)
    def get_user_ids_by_role(self, role=None): return _get_user_ids_by_role(role)
    def get_masters_for_category(self, category): return _get_masters_for_category(category)
    def save_publication_messages(self, request_id, messages): _save_publication_messages(request_id, messages)
    def get_publication_messages(self, request_id): return _get_publication_messages(request_id)
    def accept_request_for_master(self, request_id, master_id, master_username):
        return _accept_request_for_master(request_id, master_id, master_username)
    def get_user(self, uid): return _get_user(uid)
    def save_user(self, uid, un, role, cats): _save_user(uid, un, role, cats)
    def verify_user(self, uid): _verify_user(uid)
    def save_request(self, uid, un, text, cat, sub, timing=None, contact=None): return _save_request(uid, un, text, cat, sub, timing, contact)
    def get_request(self, rid): return _get_request(rid)
    def get_category_topic(self, category, chat_id): return _get_category_topic(category, chat_id)
    def save_category_topic(self, category, chat_id, thread_id): return _save_category_topic(category, chat_id, thread_id)
    def delete_all_requests(self): return _delete_all_requests()
    def reopen_after_master_refusal(self, rid, uid, reason): return _reopen_after_master_refusal(rid, uid, reason)
    def get_active_requests_for_admin(self): return _get_active_requests_for_admin()
    def archive_active_requests(self): return _archive_active_requests()
    def get_requests_by_user(self, uid): return _get_reqs_by_user(uid)
    def get_requests_by_master(self, mid): return _get_reqs_by_master(mid)
    def update_request_status(self, rid, st, mid=None, mun=None): _update_status(rid, st, mid, mun)
    def update_group_message_id(self, rid, msg_id): _update_group_message_id(rid, msg_id)
    def add_edit_history(self, rid, text, timestamp): _add_edit_history(rid, text, timestamp)
    def update_request_text(self, rid, text): _update_text(rid, text)
    def update_rating(self, mid, r): _update_rating(mid, r)
    def unsubscribe_master(self, uid): _unsub_master(uid)
    def archive_old_requests(self): _archive_old()
