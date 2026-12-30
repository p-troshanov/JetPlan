"""HTTPS за Traefik: планировщик, подтверждение входа и единственный Telegram polling."""
from datetime import datetime, timedelta, timezone
from functools import partial
import hashlib
import hmac
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
import json
import logging
import os
import re
from pathlib import Path
import secrets
import signal
import threading
import time
from urllib.parse import unquote, urlsplit

from companion.core import Database, dumps
from companion.memory import RevisionConflict
from companion.telegram import Telegram
from companion.telegram import TelegramError
from companion.core import utc_now
from companion.planning import next_due, recurrence_anchor, reschedule
from companion.web import Handler, LocalPlanner
from companion.planner_remote import routed
from planner_server.team import Team


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Application:
    def __init__(self, config, telegram=None):
        self.config = config
        self.planner = LocalPlanner(config['database'])
        self.db = self.planner.domains.db
        self.telegram = telegram or Telegram(config['bot_token'])
        self.owner = int(config['owner_id'])
        self.workspaces = {}
        self.workspace_lock = threading.Lock()
        self.wake = threading.Condition()
        self.notification_lock = threading.Lock()
        with self.db.connection() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS web_logins(id TEXT PRIMARY KEY,binding TEXT NOT NULL,expires REAL NOT NULL,status TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS web_sessions(hash TEXT PRIMARY KEY,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS web_rates(id INTEGER PRIMARY KEY,created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS relay_updates(id INTEGER PRIMARY KEY,payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS relay_meta(key TEXT PRIMARY KEY,value INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS task_images(
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL, mime TEXT NOT NULL, content BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS task_images_task ON task_images(task_id);
                CREATE TABLE IF NOT EXISTS telegram_topics(
                    chat_id TEXT NOT NULL, thread_id TEXT NOT NULL, name TEXT NOT NULL,
                    PRIMARY KEY(chat_id,thread_id));
            ''')
            c.executescript("""
                CREATE TABLE IF NOT EXISTS project_members(owner INTEGER, project TEXT, member INTEGER, PRIMARY KEY(owner,project,member));
                CREATE TABLE IF NOT EXISTS web_accounts(
                    id INTEGER PRIMARY KEY, username TEXT NOT NULL, name TEXT NOT NULL,
                    hotkey TEXT NOT NULL DEFAULT 'ctrl+q');
                CREATE TABLE IF NOT EXISTS web_invites(hash TEXT PRIMARY KEY, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS web_account_logins(
                    id TEXT PRIMARY KEY, binding TEXT NOT NULL UNIQUE, expires REAL NOT NULL,
                    status TEXT NOT NULL, invite TEXT, account_id INTEGER);
                CREATE TABLE IF NOT EXISTS web_account_sessions(
                    hash TEXT PRIMARY KEY, expires REAL NOT NULL, account_id INTEGER NOT NULL);
            """)
            c.execute("INSERT OR IGNORE INTO web_accounts(id,username,name) VALUES(?,'pasha','Паша')", (self.owner,))
            c.execute("INSERT OR IGNORE INTO relay_meta VALUES('offset',?)", (config.get('initial_offset', 0),))

        self.project_lock = threading.RLock()
        self.team = Team(self.db)

    def session(self, token):
        if not token:
            return None
        with self.db.connection() as c:
            key, now = digest(token), time.time()
            row = c.execute('SELECT account_id FROM web_account_sessions WHERE hash=? AND expires>?', (key, now)).fetchone()
            if row:
                return row['account_id']
            if c.execute('SELECT 1 FROM web_sessions WHERE hash=? AND expires>?', (key, now)).fetchone():
                return self.owner
        return None

    def workspace(self, account):
        if account == self.owner:
            return self.planner
        with self.workspace_lock:
            if account not in self.workspaces:
                folder = self.db.path.parent / 'accounts' / str(account)
                folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                planner = LocalPlanner(folder / 'planner.sqlite3')
                with planner.domains.db.connection() as c:
                    c.execute('CREATE TABLE IF NOT EXISTS task_images(id TEXT PRIMARY KEY, task_id TEXT NOT NULL, mime TEXT NOT NULL, content BLOB NOT NULL)')
                    c.execute('CREATE INDEX IF NOT EXISTS task_images_task ON task_images(task_id)')
                self.workspaces[account] = planner
            return self.workspaces[account]

    def profile(self, account, method, body):
        with self.db.connection() as c:
            if method == 'PUT' and 'first_name' in body:
                name = body['first_name']
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or not name.strip().isprintable():
                    raise ValueError('Укажи имя длиной от 1 до 60 символов без переносов строк.')
                c.execute('UPDATE web_accounts SET name=? WHERE id=?', (name.strip(), account))
            if method == 'PUT' and 'task_hotkey' in body:
                hotkey = body.get('task_hotkey')
                if not isinstance(hotkey, str) or not re.fullmatch(r'(?:(?:ctrl|alt|shift|meta)\+){0,4}[a-z0-9]', hotkey.casefold()):
                    raise ValueError('Укажи сочетание клавиш, например Ctrl+Q.')
                c.execute('UPDATE web_accounts SET hotkey=? WHERE id=?', (hotkey.casefold(), account))
            row = c.execute('SELECT * FROM web_accounts WHERE id=?', (account,)).fetchone()
        return {'id': str(account), 'username': row['username'], 'first_name': row['name'],
                'task_hotkey': row['hotkey'], 'is_owner': account == self.owner,
                'ai_api_key_configured': False, 'stt_api_key_configured': False}

    def invite(self):
        token = secrets.token_urlsafe(24)
        with self.db.transaction() as c:
            c.execute('DELETE FROM web_invites WHERE expires<=?', (time.time(),))
            if c.execute('SELECT count(*) FROM web_invites').fetchone()[0] >= 100:
                raise ValueError('Слишком много действующих приглашений.')
            c.execute('INSERT INTO web_invites VALUES(?,?)', (digest(token), time.time() + 86400))
        return self.config['url'] + '/login#invite=' + token

    def telegram_login(self, invite):
        if not isinstance(invite, str) or len(invite) > 64:
            raise ValueError('Некорректное приглашение.')
        now = time.time()
        identity, binding = secrets.token_hex(16), secrets.token_urlsafe(32)
        with self.db.transaction() as c:
            c.execute('DELETE FROM web_account_logins WHERE expires+300<?', (now,))
            c.execute('DELETE FROM web_account_sessions WHERE expires<?', (now,))
            if c.execute("SELECT count(*) FROM web_account_logins WHERE status='pending' AND expires>?", (now,)).fetchone()[0] >= 1000:
                raise ValueError('Слишком много запросов. Повтори вход позже.')
            token_hash = digest(invite) if invite else None
            if token_hash and not c.execute('SELECT 1 FROM web_invites WHERE hash=? AND expires>?', (token_hash, now)).fetchone():
                raise ValueError('Приглашение истекло или уже использовано.')
            c.execute("INSERT INTO web_account_logins(id,binding,expires,status,invite) VALUES(?,?,?,'pending',?)",
                      (identity, digest(binding), now + 300, token_hash))
        return {'request_id': identity, 'code': identity[-6:],
                'telegram_url': 'https://t.me/my_aizek_bot?start=jp_' + identity}, binding

    def telegram_start(self, message):
        identity = message['text'].split()[-1].removeprefix('jp_')
        sender = message['from']['id']
        with self.db.connection() as c:
            row = c.execute("SELECT invite,account_id FROM web_account_logins WHERE id=? AND status='pending' AND expires>?",
                            (identity, time.time())).fetchone()
            registered = c.execute('SELECT 1 FROM web_accounts WHERE id=?', (sender,)).fetchone()
        if not row or row['account_id'] is not None or not (registered or row['invite']):
            self.telegram.send(sender, 'Для входа открой JetPlan. Для регистрации понадобится действующее приглашение.')
            return
        self.telegram.send(sender, '🔐 JetPlan. Сверь код с браузером: ' + identity[-6:] + '. Подтверждай только свой запрос.',
                           {'inline_keyboard': [[{'text': 'Впустить', 'callback_data': 'join:' + identity}]]})

    def approve_account(self, identity, sender):
        account = sender['id']
        now = time.time()
        with self.db.transaction() as c:
            login = c.execute("SELECT invite FROM web_account_logins WHERE id=? AND account_id IS NULL AND status='pending' AND expires>?",
                              (identity, now)).fetchone()
            if not login:
                return False
            if not c.execute('SELECT 1 FROM web_accounts WHERE id=?', (account,)).fetchone():
                if not login['invite'] or not c.execute('DELETE FROM web_invites WHERE hash=? AND expires>?', (login['invite'], now)).rowcount:
                    return False
                name = ' '.join(filter(None, (sender.get('first_name'), sender.get('last_name')))).strip()
                c.execute('INSERT INTO web_accounts(id,username,name) VALUES(?,?,?)',
                          (account, sender.get('username', ''), name or 'Пользователь Telegram'))
            c.execute("UPDATE web_account_logins SET status='approved',account_id=? WHERE id=?", (account, identity))
            return True

    def start_login(self, username):
        now = time.time()
        with self.db.transaction() as c:
            c.execute('DELETE FROM web_rates WHERE created<?', (now - 600,))
            if c.execute('SELECT count(*) FROM web_rates').fetchone()[0] >= 5:
                raise ValueError('Слишком много запросов. Подожди несколько минут.')
            c.execute('INSERT INTO web_rates(created) VALUES(?)', (now,))
            c.execute('DELETE FROM web_logins WHERE expires+300<?', (now,))
            c.execute('DELETE FROM web_sessions WHERE expires<?', (now,))
        # Username only chooses the owner; approval always checks numeric Telegram ID.
        owner = self.telegram.call('getChat', {'chat_id': self.owner})
        identity, binding = secrets.token_hex(10), secrets.token_urlsafe(32)
        eligible = username.strip().lstrip('@').casefold() == str(owner.get('username', '')).casefold() and bool(owner.get('username'))
        with self.db.connection() as c:
            c.execute('INSERT INTO web_logins(id,binding,expires,status) VALUES(?,?,?,?)', (identity, digest(binding), now + 300, 'pending' if eligible else 'unknown'))
        if eligible:
            self.telegram.send(self.owner, '🔐 Запрос входа в планировщик jetplan.site.\nКод запроса: ' + identity[-6:] + '\nПодтверждай только свой вход. Запрос действует 5 минут.',
                {'inline_keyboard': [[{'text': 'Впустить', 'callback_data': 'login:' + identity + ':yes'},
                                      {'text': 'Отклонить', 'callback_data': 'login:' + identity + ':no'}]]})
        return {'request_id': identity, 'code': identity[-6:]}, binding

    def login_status(self, identity, binding):
        if not binding:
            return {'status': 'expired'}, None
        with self.db.transaction() as c:
            key = digest(binding)
            table = 'web_account_logins'
            row = c.execute("SELECT * FROM web_account_logins WHERE binding=? AND (?='' OR id=?)",
                            (key, identity, identity)).fetchone()
            if not row:
                table = 'web_logins'
                row = c.execute("SELECT * FROM web_logins WHERE binding=? AND (?='' OR id=?)",
                                (key, identity, identity)).fetchone()
            expiry = row['expires'] + (300 if row['status'] == 'approved' else 0) if row else 0
            if not row or expiry < time.time() or row['status'] == 'used':
                return {'status': 'expired'}, None
            if row['status'] == 'approved':
                token = secrets.token_urlsafe(48)
                expiry = time.time() + 7 * 86400
                if table == 'web_account_logins' and row['account_id'] != self.owner:
                    c.execute('INSERT INTO web_account_sessions VALUES(?,?,?)', (digest(token), expiry, row['account_id']))
                else:
                    c.execute('INSERT INTO web_sessions VALUES(?,?)', (digest(token), expiry))
                c.execute(f"UPDATE {table} SET status='used' WHERE id=?", (row['id'],))
                return {'status': 'approved'}, token
            return {'status': 'denied' if row['status'] == 'denied' else 'pending',
                    'request_id': row['id'], 'code': row['id'][-6:],
                    'telegram_url': 'https://t.me/my_aizek_bot?start=jp_' + row['id'] if table == 'web_account_logins' else None}, None

    def accept_update(self, update):
        self.observe_topic(update)
        callback = update.get('callback_query', {})
        data = callback.get('data', '')
        message = update.get('message', {})
        chat = message.get('chat', {})
        if chat.get('type') == 'private' and re.fullmatch(r'/start jp_[a-f0-9]{32}', message.get('text', '')):
            self.telegram_start(message)
        elif data.startswith('jr:'):
            self.reminder_callback(callback)
        elif data.startswith('join:'):
            sender = callback.get('from', {})
            private_chat = callback.get('message', {}).get('chat', {})
            accepted = private_chat.get('type') == 'private' and private_chat.get('id') == sender.get('id') and self.approve_account(data[5:], sender)
            try:
                self.telegram.answer_callback(callback['id'], 'Вход подтверждён. Вернись в JetPlan.' if accepted else 'Запрос истёк или недоступен.')
            except TelegramError:
                pass
        elif data.startswith('login:'):
            pieces = data.split(':')
            accepted = False
            if len(pieces) == 3 and pieces[2] in {'yes', 'no'} and callback.get('from', {}).get('id') == self.owner:
                with self.db.transaction() as c:
                    accepted = bool(c.execute("UPDATE web_logins SET status=? WHERE id=? AND length(id)=20 AND status='pending' AND expires>?",
                        ('approved' if pieces[2] == 'yes' else 'denied', pieces[1], time.time())).rowcount)
            try:
                self.telegram.answer_callback(callback['id'], 'Вход подтверждён' if accepted and pieces[-1] == 'yes' else 'Запрос закрыт или недоступен')
                message = callback.get('message', {})
                if callback.get('from', {}).get('id') == self.owner and message.get('chat', {}).get('id') == self.owner:
                    if accepted:
                        text = ('✅ Вход подтверждён. Вернись во вкладку планировщика.' if pieces[-1] == 'yes'
                                else '⛔ Вход отклонён. Доступ к планировщику не открыт.')
                    else:
                        text = '⌛ Этот запрос уже закрыт или истёк. Если вход не открылся, запроси его заново на jetplan.site.'
                    self.telegram.call('editMessageText', {'chat_id': self.owner, 'message_id': message['message_id'],
                                                          'text': text, 'reply_markup': {'inline_keyboard': []}})
            except Exception:
                pass
        elif (chat.get('type') != 'private' or chat.get('id') == self.owner) and (
            callback.get('message', {}).get('chat', {}).get('type') != 'private' or callback.get('from', {}).get('id') == self.owner
        ):
            with self.db.connection() as c:
                c.execute('INSERT OR IGNORE INTO relay_updates VALUES(?,?)', (update['update_id'], dumps(update)))
        with self.db.connection() as c:
            c.execute("UPDATE relay_meta SET value=max(value,?) WHERE key='offset'", (update['update_id'] + 1,))
        with self.wake:
            self.wake.notify_all()

    def observe_topic(self, update):
        message = update.get('message', {})
        chat = message.get('chat', {})
        if chat.get('type') != 'supergroup' or not message.get('message_thread_id'):
            return
        thread = str(message['message_thread_id'])
        service = message.get('forum_topic_created') or message.get('forum_topic_edited') or {}
        reply = message.get('reply_to_message', {})
        if not service and str(reply.get('message_id')) == thread:
            service = reply.get('forum_topic_created', {})
        name = service.get('name')
        if not name and message.get('from', {}).get('id') != self.owner:
            return
        with self.db.connection() as c:
            c.execute('INSERT INTO telegram_topics VALUES(?,?,?) ON CONFLICT(chat_id,thread_id) DO UPDATE SET name=CASE WHEN excluded.name!=\'\' THEN excluded.name ELSE telegram_topics.name END',
                      (str(chat['id']), thread, name or ''))

    def prepare_project(self, body, *, account=None):
        account = self.owner if account is None else account
        body = dict(body)
        if 'notification_chat_id' not in body:
            body.pop('notification_thread_id', None)
            body.pop('notification_topic_name', None)
            return body
        chat = body.get('notification_chat_id')
        if not isinstance(chat, str):
            raise ValueError('Укажи числовой ID Telegram-чата.')
        chat = chat.strip()
        body['notification_chat_id'] = chat or None
        topic = body.pop('notification_topic_input', '')
        if not isinstance(topic, str):
            raise ValueError('Укажи название или числовой ID темы.')
        topic = topic.strip()
        body.update(notification_thread_id=None, notification_topic_name=None)
        if not chat:
            if topic:
                raise ValueError('Для темы сначала укажи ID чата.')
            return body
        import re
        if not re.fullmatch(r'-?[1-9][0-9]{0,15}', chat):
            raise ValueError('Укажи числовой ID Telegram-чата, например -1001234567890.')
        if account != self.owner and (chat != str(account) or topic):
            raise ValueError('Для личного проекта укажи свой ID Telegram без темы.')
        try:
            info = self.telegram.call('getChat', {'chat_id': int(chat)})
        except TelegramError:
            raise ValueError('Бот не видит этот чат. Добавь @my_aizek_bot в чат и проверь ID.') from None
        if info.get('type') == 'private' and int(chat) != account:
            raise ValueError('Для личных сообщений можно указать только свой чат.')
        if topic:
            if not info.get('is_forum'):
                raise ValueError('В этом чате нет тем. Оставь поле темы пустым.')
            with self.db.connection() as c:
                topics = [dict(r) for r in c.execute('SELECT thread_id,name FROM telegram_topics WHERE chat_id=?', (chat,))]
            link = re.fullmatch(r'(?:https?://)?t[.]me/c/([0-9]+)/([0-9]+)(?:/[0-9]+)?/?(?:[?][^#]*)?', topic)
            if link:
                if chat != '-100' + link[1]:
                    raise ValueError('Ссылка на тему относится к другому чату.')
                from urllib.parse import parse_qs, urlsplit
                topic = parse_qs(urlsplit(topic).query).get('thread', [link[2]])[0]
            if topic.isascii() and topic.isdigit():
                if topic == chat.removeprefix('-100') or not 0 < int(topic) <= 2147483647:
                    raise ValueError('Проверь ID темы. Вставь ссылку на тему, а не ID группы.')

                thread = str(int(topic))
                name = next((t['name'] for t in topics if t['thread_id'] == thread), '')
            else:
                matches = [t for t in topics if t['name'].casefold() == topic.casefold()]
                if len(matches) != 1:
                    raise ValueError('Тема не найдена или название повторяется. Укажи числовой ID из ссылки на сообщение в теме.')
                thread, name = matches[0]['thread_id'], matches[0]['name']
            body.update(notification_thread_id=thread, notification_topic_name=name or None)
        return body

    def deliver_completions(self, db=None, *, shared=False):
        """Уведомления создаются в транзакции задачи, Telegram вызывается после коммита."""
        if shared:
            return self.team.deliver(self.telegram)
        db = self.db if db is None else db
        with self.notification_lock:
            with db.connection() as c:
                pending = [dict(r) for r in c.execute("SELECT * FROM planning_notifications WHERE status='queued' AND retry_at<=? ORDER BY completion_id>=0,abs(completion_id) LIMIT 20", (time.time(),))]
            for item in pending:
                try:
                    options = {'message_thread_id': int(item['thread_id'])} if item['thread_id'] else {}
                    self.telegram.send(item['chat_id'], item['text'], **options)
                except Exception as error:
                    # Не публиковать URL/секреты из произвольного исключения.
                    code = error.code if isinstance(error, TelegramError) else 0
                    delivery_error = 'Telegram: ошибка доставки' + (' (' + str(code) + ')' if code else '')
                    if code == 400 and 'message thread not found' in str(error).lower():
                        delivery_error = 'Telegram не нашёл тему. Проверь ссылку на тему в настройках проекта.'
                    wait = max(10, min(300, 10 * 2 ** min(item['attempts'], 5)), getattr(error, 'retry_after', 0))
                    with db.connection() as c:
                        c.execute('UPDATE planning_notifications SET attempts=attempts+1,retry_at=?,error=? WHERE completion_id=?',
                                  (time.time() + wait, delivery_error, item['completion_id']))
                else:
                    with db.connection() as c:
                        c.execute("UPDATE planning_notifications SET status='sent',sent_at=?,error=NULL WHERE completion_id=?", (utc_now(), item['completion_id']))

    def relay(self, offset, timeout=20):
        if type(offset) is not int or offset < 0 or type(timeout) is not int or not 0 <= timeout <= 25:
            raise ValueError('Некорректный offset/timeout')
        deadline = time.monotonic() + timeout
        while True:
            with self.db.connection() as c:
                c.execute('DELETE FROM relay_updates WHERE id<?', (offset,))
                rows = c.execute('SELECT payload FROM relay_updates WHERE id>=? ORDER BY id LIMIT 100', (offset,)).fetchall()
            if rows or time.monotonic() >= deadline:
                return [json.loads(r[0]) for r in rows]
            with self.wake:
                self.wake.wait(min(1, deadline - time.monotonic()))

    def poll(self):
        while True:
            try:
                with self.db.connection() as c:
                    offset = c.execute("SELECT value FROM relay_meta WHERE key='offset'").fetchone()[0]
                # No other process is allowed to call getUpdates after cutover.
                updates = self.telegram.call('getUpdates', {'offset': offset, 'timeout': 20, 'allowed_updates': ['message', 'callback_query']}, timeout=35)
                for update in updates:
                    self.accept_update(update)
            except Exception:
                time.sleep(3)

    def send_reminder(self, planner, account, payload, keyboard=None):
        task_id = payload.get('web_task_id') or payload.get('task_id')
        if task_id:
            task = planner.get('task', task_id)['data']
            if task['status'] in {'done', 'cancelled', 'archived'}:
                return
            if task.get('project_id'):
                project = planner.get('project', task['project_id'])['data']
                chat = project.get('notification_chat_id')
                if chat and project['status'] not in {'archived', 'cancelled'}:
                    thread = project.get('notification_thread_id')
                    options = {'message_thread_id': int(thread)} if thread else {}
                    text = '🔔 ' + project['title'] + ' · ' + (task.get('text') or task['title'])
                    self.telegram.send(chat, text[:4000], **options)
                    return
        if keyboard:
            return self.telegram.send(account, '🔔 ' + payload['text'], keyboard)
        return self.telegram.send(account, '🔔 ' + payload['text'])

    def reminder_occurrence(self, planner, task, due, minutes, now):
        data = task['data']
        if not data.get('recurrence_rule'):
            return due, None
        with planner.domains.db.connection() as connection:
            series = recurrence_anchor(connection, task['id'], data)
        offset = timedelta(minutes=minutes)
        while True:
            following = datetime.fromisoformat(next_due({**series, 'due_at': (due + offset).isoformat()})) - offset
            if following > now:
                return due, following
            due = following

    def deliver_reminder(self, planner, account, run):
        scheduler = planner.scheduler
        scenario = run['scenario']
        payload = scenario['spec']['payload']
        task_id = payload.get('web_task_id') or payload.get('snooze_task_id')
        if not task_id:
            self.send_reminder(planner, account, payload)
            scheduler.complete(run['id'], run['lease_token'])
            return

        task = planner.domains.query({'action': 'task.get', 'id': task_id})['item']
        root = scheduler.get(payload['root_id']) if 'root_id' in payload else scenario
        if not self.reminder_is_current(task, root) or (
            'root_version' in payload and root['version'] != payload['root_version']
        ):
            scheduler.complete(run['id'], run['lease_token'])
            return
        minutes = payload['minutes']
        following = None
        if 'occurrence' in payload:
            occurrence = payload['occurrence']
        else:
            due, following = self.reminder_occurrence(
                planner, task, datetime.fromisoformat(run['due_at']), minutes, datetime.now(timezone.utc))
            occurrence = (due + timedelta(minutes=minutes)).isoformat()

        keyboard = {'inline_keyboard': [
            [{'text': '✅ Сделано', 'callback_data': 'jr:' + run['id'] + ':done'}],
            [{'text': 'Через 15 минут', 'callback_data': 'jr:' + run['id'] + ':15'},
             {'text': 'Через час', 'callback_data': 'jr:' + run['id'] + ':60'}],
        ]}
        messages = self.send_reminder(planner, account, payload, keyboard)
        scheduler.complete(run['id'], run['lease_token'],
                           result={'message_id': messages[-1]['message_id'], 'occurrence': occurrence} if messages else None,
                           next_due_at=following)

    @staticmethod
    def reminder_is_current(task, root):
        if not task or root['status'] in {'paused', 'cancelled'}:
            return False
        data = task['data']
        if data['status'] in {'done', 'cancelled', 'archived'} or not data.get('due_at'):
            return False
        spec = root['spec']
        payload = spec['payload']
        due = datetime.fromisoformat(data['due_at']) - timedelta(minutes=payload['minutes'])
        return due == datetime.fromisoformat(spec['initial_due_at']) and payload['text'] == (data.get('text') or data['title'])

    def apply_reminder_button(self, planner, run_id, action, message_id):
        scheduler = planner.scheduler
        with planner.lock, planner.domains.db.transaction() as connection:
            run = scheduler._run(connection, run_id)
            receipt = run['result'] or {}
            if run['status'] != 'done' or receipt.get('message_id') != message_id:
                return None
            if 'answer' in receipt:
                return receipt['answer']

            scenario = run['scenario']
            payload = scenario['spec']['payload']
            root = scheduler._scenario(connection, payload['root_id']) if 'root_id' in payload else scenario
            task_id = root['spec']['payload'].get('web_task_id')
            if not task_id:
                return None
            task = planner.domains.query({'action': 'task.get', 'id': task_id}, connection=connection)['item']
            if root['version'] != payload.get('root_version', run['version']) or not self.reminder_is_current(task, root):
                return None

            source = 'jetplan-reminder:' + run_id
            if action == 'done':
                occurrence = receipt['occurrence']
                if datetime.fromisoformat(occurrence) > datetime.fromisoformat(task['data']['due_at']):
                    task = planner.domains.apply(
                        {'action': 'task.upsert', 'id': task_id, 'expected_revision': task['revision'],
                         'data': reschedule(task['data'], occurrence)}, source, connection=connection)
                updated = planner.domains.apply(
                    {'action': 'task.complete', 'id': task_id, 'expected_revision': task['revision']},
                    source, connection=connection)
                planner.sync_reminder(updated, True, payload['minutes'], connection=connection)
                answer = '✅ Сделано'
            else:
                due = datetime.now(timezone.utc) + timedelta(minutes=int(action))
                if root['status'] == 'scheduled' and due >= datetime.fromisoformat(root['next_due_at']):
                    answer = 'Следующее напоминание уже по расписанию'
                else:
                    scheduler.schedule(due_at=due, source_id=source, connection=connection,
                                       payload={'text': payload['text'], 'minutes': payload['minutes'],
                                                'snooze_task_id': task_id, 'root_id': root['id'],
                                                'root_version': root['version'], 'occurrence': receipt['occurrence']})
                    answer = '⏰ Отложено на 15 минут' if action == '15' else '⏰ Отложено на час'
            receipt['answer'] = answer
            connection.execute('UPDATE scheduler_runs SET result=? WHERE id=?', (dumps(receipt), run_id))
            return answer

    def reminder_callback(self, callback):
        message = callback.get('message', {})
        chat = message.get('chat', {})
        account = callback.get('from', {}).get('id')
        match = re.fullmatch(r'jr:([a-f0-9]{32}):(done|15|60)', callback['data'])
        answer = None
        if match and type(account) is int and chat.get('type') == 'private' and chat.get('id') == account:
            with self.db.connection() as connection:
                allowed = connection.execute('SELECT 1 FROM web_accounts WHERE id=?', (account,)).fetchone()
            if allowed and type(message.get('message_id')) is int:
                try:
                    answer = self.apply_reminder_button(self.workspace(account), *match.groups(), message['message_id'])
                except KeyError:
                    pass
        try:
            self.telegram.answer_callback(callback['id'], answer or 'Напоминание уже недоступно')
            if answer:
                self.telegram.call('editMessageText', {
                    'chat_id': account, 'message_id': message['message_id'],
                    'text': message.get('text', '')[:3500].removesuffix('\n\n' + answer) + '\n\n' + answer,
                    'reply_markup': {'inline_keyboard': []}})
        except TelegramError:
            logging.warning('Не удалось обновить сообщение напоминания в Telegram')

    def remind(self, notifications=True):
        while True:
            try:
                with self.db.connection() as c:
                    accounts = [row['id'] for row in c.execute('SELECT id FROM web_accounts')]
                if notifications:
                    try:
                        self.deliver_completions(shared=True)
                    except Exception:
                        pass
                for account in accounts:
                    try:
                        planner = self.workspace(account)
                        planner.roll_overdue_tasks()
                    except Exception:
                        logging.exception('Не удалось выполнить ежедневный перенос задач')
                        continue
                    if not notifications:
                        continue
                    try:
                        self.deliver_completions(planner.domains.db)
                        with planner.lock:
                            planner.reconcile_reminders()
                            scheduler = planner.scheduler
                            for run in scheduler.tick(limit=10):
                                try:
                                    self.deliver_reminder(planner, account, run)
                                except Exception:
                                    logging.exception('Не удалось отправить напоминание')
                                    scheduler.release(run['id'], run['lease_token'])
                    except Exception:
                        continue
            except Exception:
                pass
            time.sleep(2 if notifications else 30)


class ServerHandler(Handler):
    def __init__(self, *args, app, directory, **kwargs):
        self.app = app
        super().__init__(*args, planner=app.planner, directory=directory, **kwargs)

    def trusted(self):
        config = self.app.config
        origin = self.headers.get('Origin')
        return self.headers.get('Host') == urlsplit(config['url']).netloc and (not origin or origin == config['url'])

    def cookies(self):
        try:
            cookie = SimpleCookie(self.headers.get('Cookie', ''))
            return {k: v.value for k, v in cookie.items()}
        except Exception:
            return {}

    def end_headers(self):
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        if getattr(self, 'set_cookie', None):
            self.send_header('Set-Cookie', self.set_cookie)
        super().end_headers()

    def api(self):
        path = urlsplit(self.path).path
        parts = path.split('/')
        if len(parts) in (5, 6) and parts[1:3] == ['api', 'tasks'] and parts[4] == 'images':
            return self.images(unquote(parts[3]), parts[5] if len(parts) == 6 else None)
        bridge = path.startswith('/bridge/')
        if not self.trusted():
            return self.json(403, {'detail': 'Недопустимый источник'})
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 <= size <= 1048576:
                raise ValueError('Запрос слишком большой')
            body = json.loads(self.rfile.read(size)) if size else {}
            if not isinstance(body, dict):
                raise ValueError('Нужен JSON объект')
            if bridge:
                if self.command != 'POST' or not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + self.app.config['api_key']):
                    return self.json(401, {'detail': 'Требуется доступ службы'})
                if self.headers.get('X-JetPlan-Owner', str(self.app.owner)) != str(self.app.owner):
                    return self.json(403, {'detail': 'Служебный ключ привязан к аккаунту владельца'})
                if path == '/bridge/updates':
                    return self.json(200, self.app.relay(body.get('offset', 0), body.get('timeout', 20)))
                if path == '/bridge/changes':
                    cursor = body.get('cursor', 0)
                    if type(cursor) is not int or cursor < 0:
                        raise ValueError('Некорректный курсор')
                    with self.app.db.connection() as c:
                        rows = [dict(r) for r in c.execute('SELECT * FROM domains_audit WHERE seq>? ORDER BY seq LIMIT 100', (cursor,))]
                    return self.json(200, {'items': rows})
                operation = body.get('operation', {})
                if not routed(operation.get('action')) and operation.get('action') != 'audit.list':
                    raise ValueError('Область не входит в планировщик')
                if path == '/bridge/query':
                    return self.json(200, self.planner.bridge_query(operation))
                if path == '/bridge/apply':
                    return self.json(200, self.planner.bridge_apply(operation, body['source_id']))
                raise KeyError(path)
            if self.command != 'GET' and self.headers.get('Origin') != self.app.config['url']:
                return self.json(403, {'detail': 'Нужен исходный сайт'})
            cookies = self.cookies()
            if path == '/api/login/request' and self.command == 'POST':
                result, binding = (self.app.start_login(body['username']) if 'username' in body
                                   else self.app.telegram_login(body.get('invite', '')))
                self.set_cookie = 'isaac_login=' + binding + '; Path=/api/login; HttpOnly; Secure; SameSite=Strict; Max-Age=600'
                return self.json(200, result)
            if path == '/api/login/status' and self.command == 'POST':
                result, token = self.app.login_status(body.get('request_id', ''), cookies.get('isaac_login', ''))
                if token:
                    self.set_cookie = 'isaac_session=' + token + '; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=604800'
                return self.json(200, result)
            if path == '/api/health' and self.command == 'GET':
                return self.json(200, {'app': 'isaac-planner', 'status': 'ok'})
            account = self.app.session(cookies.get('isaac_session', ''))
            if account is None:
                return self.json(401, {'detail': 'Войди через Айзека'})
            if path == '/api/login/logout' and self.command == 'POST':
                with self.app.db.connection() as c:
                    key = digest(cookies['isaac_session'])
                    c.execute('DELETE FROM web_sessions WHERE hash=?', (key,))
                    c.execute('DELETE FROM web_account_sessions WHERE hash=?', (key,))
                self.set_cookie = 'isaac_session=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0'
                return self.json(200, {'ok': True})
            if path == '/api/settings/overdue-rollover' and self.command in {'GET', 'PUT'}:
                return self.json(200, self.app.workspace(account).rollover_settings(self.command, body))
            if path == '/api/auth/me' and self.command in {'GET', 'PUT'}:
                return self.json(200, self.app.profile(account, self.command, body))
            if path == '/api/shared/participants' and self.command == 'GET':
                return self.json(200, [member for member in self.app.team.members() if member['id'] != str(account)])
            if path == '/api/shared/tasks' and self.command == 'GET':
                return self.json(200, self.app.team.list(account))
            if path == '/api/shared/tasks' and self.command == 'POST':
                destination = (None, None)
                project_id = body.get('notification_project')
                if project_id:
                    if account != self.app.owner:
                        return self.json(403, {'detail': 'Чат проекта выбирает владелец JetPlan'})
                    project = self.app.planner.get('project', project_id)['data']
                    chat = project.get('notification_chat_id')
                    if not chat or not str(chat).startswith('-') or project['status'] in {'archived', 'cancelled'}:
                        raise ValueError('В проекте должен быть настроен активный групповой чат.')
                    destination = (str(chat), project.get('notification_thread_id'))
                return self.json(201, self.app.team.create(account, body, destination))
            if len(parts) == 6 and parts[1:4] == ['api', 'shared', 'tasks'] and parts[5] == 'complete' and self.command == 'POST':
                return self.json(200, self.app.team.complete(account, parts[4]))
            if path == '/api/invites' and self.command == 'POST':
                if account != self.app.owner:
                    return self.json(403, {'detail': 'Приглашения создаёт владелец JetPlan'})
                return self.json(201, {'url': self.app.invite()})
            if path.startswith('/api/categories') and self.command in {'POST', 'PUT'}:
                body = self.app.prepare_project(body, account=account)
            planner = self.app.workspace(account)
            if path == '/api/notes' or path.startswith('/api/notes/'):
                from planner_server.notes import request as notes_request
                return self.json(200, notes_request(planner, self.command, path, body))
            from planner_server import projects
            paging = path == '/api/tasks/page' and self.command == 'POST'
            with self.app.project_lock:
                if paging:
                    from planner_server.task_pages import task_page
                    result = projects.request(self.app, account, 'GET', '/api/tasks', {})
                    order = planner.domains.db.get_state('web_task_manual_order', [])
                else:
                    result = projects.request(self.app, account, self.command, path, body)
            for item in result if isinstance(result, list) else (result,):
                if isinstance(item, dict) and 'user_id' in item:
                    item['user_id'] = str(account)
            if path == '/api/categories' and isinstance(result, list):
                with planner.domains.db.connection() as c:
                    for project in result:
                        if project.get('guest'): continue
                        last = c.execute('SELECT status,error FROM planning_notifications WHERE project_id=? ORDER BY completion_id DESC LIMIT 1', (project['id'],)).fetchone()
                        project['notification_error'] = last['error'] if last else None
            tasks = result if (paging or path == '/api/tasks') and isinstance(result, list) else (
                [result] if path.startswith('/api/tasks') and isinstance(result, dict) and 'description' in result else []
            )
            if tasks:
                with planner.domains.db.connection() as c:
                    attached = {r[0] for r in c.execute('SELECT DISTINCT task_id FROM task_images')}
                images_by_owner = {None: attached}
                for task in tasks:
                    source, raw = projects.split_id(task['id']) if task.get('guest') else (None, task['id'])
                    if source not in images_by_owner:
                        with self.app.workspace(source).domains.db.connection() as conn:
                            images_by_owner[source] = {r[0] for r in conn.execute('SELECT DISTINCT task_id FROM task_images')}
                    task['has_images'] = raw in images_by_owner[source]
            self.json(200, task_page(result, order, body) if paging else result)
        except RevisionConflict as error:
            self.json(409, {'detail': str(error)})
        except KeyError:
            self.json(404, {'detail': 'Запись не найдена'})
        except (ValueError, TypeError, AttributeError) as error:
            self.json(400, {'detail': str(error)})
        except Exception:
            self.json(503, {'detail': 'Служба временно недоступна. Повтори позже.'})

    def images(self, task_id, image_id):
        if not self.trusted() or (self.command != 'GET' and self.headers.get('Origin') != self.app.config['url']):
            return self.json(403, {'detail': 'Недопустимый источник'})
        account = self.app.session(self.cookies().get('isaac_session', ''))
        if account is None:
            return self.json(401, {'detail': 'Войди через Айзека'})
        try:
            from planner_server.projects import resolve_task
            from planner_server.attachments import read_changes, save_changes, valid_image
            if self.command == 'PUT' and image_id is None:
                resolve_task(self.app, account, task_id)
                try:
                    changes = read_changes(self.headers, self.rfile)
                except ValueError as error:
                    return self.json(400, {'detail': str(error)})
                with self.app.project_lock:
                    planner, raw = resolve_task(self.app, account, task_id)
                    if planner.get('task', raw)['data']['status'] == 'archived':
                        raise KeyError(raw)
                    ids = save_changes(planner.domains.db, raw, *changes)
                if ids is None:
                    return self.json(409, {'detail': 'Вложения изменились. Открой задачу заново.'})
                return self.json(200, ids)
            planner, task_id = resolve_task(self.app, account, task_id)
            if planner.get('task', task_id)['data']['status'] == 'archived':
                raise KeyError(task_id)
            with planner.domains.db.connection() as c:
                if self.command == 'GET' and image_id is None:
                    ids = c.execute('SELECT id FROM task_images WHERE task_id=? ORDER BY rowid', (task_id,))
                    return self.json(200, [r[0] for r in ids])
                if self.command == 'GET':
                    row = c.execute('SELECT mime,content FROM task_images WHERE task_id=? AND id=?',
                                    (task_id, image_id)).fetchone()
                    if row is None:
                        raise KeyError(image_id)
                    self.send_response(200)
                    self.send_header('Content-Type', row['mime'])
                    self.send_header('Content-Length', str(len(row['content'])))
                    self.send_header('Cache-Control', 'private, no-store')
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    self.end_headers()
                    self.wfile.write(row['content'])
                    return
                if self.command != 'POST' or image_id is not None:
                    return self.json(405, {'detail': 'Метод не поддерживается'})
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 8 * 1024 * 1024:
                    return self.json(413, {'detail': 'Размер изображения должен быть не больше 8 МБ'})
                content = self.rfile.read(size)
                mime = self.headers.get('Content-Type')
                if len(content) != size or not valid_image(mime, content):
                    return self.json(415, {'detail': 'Поддерживаются изображения PNG, JPEG, GIF и WebP'})
                c.execute('BEGIN IMMEDIATE')
                if c.execute('SELECT count(*) FROM task_images WHERE task_id=?', (task_id,)).fetchone()[0] >= 10:
                    return self.json(409, {'detail': 'К задаче можно прикрепить до 10 изображений'})
                identity = secrets.token_hex(16)
                c.execute('INSERT INTO task_images VALUES(?,?,?,?)', (identity, task_id, mime, content))
            self.json(201, {'id': identity})
        except KeyError:
            self.json(404, {'detail': 'Запись не найдена'})
        except ValueError:
            self.json(400, {'detail': 'Некорректный запрос'})

    def do_GET(self):
        if self.path.startswith(('/api/', '/bridge/')) and self.path != '/api/version':
            return self.api()
        route = urlsplit(self.path).path
        if route in {'/login', '/login/', '/shared', '/shared/', '/projects', '/projects/'}:
            self.path = '/'
        return super().do_GET()

    do_POST = api
    do_PUT = api
    do_DELETE = api


def main():
    config = json.loads(Path(os.environ.get('PLANNER_CONFIG', '/run/secrets/config.json')).read_text())
    app = Application(config)
    # Explicit flag allows staging the site without competing with local polling.
    if config.get('poll_enabled'):
        webhook = app.telegram.call('getWebhookInfo')
        if webhook.get('url'):
            raise RuntimeError('У бота настроен webhook; запуск polling запрещён')
        threading.Thread(target=app.poll, daemon=True).start()
    threading.Thread(target=app.remind, args=(bool(config.get('poll_enabled')),), daemon=True).start()
    server = ThreadingHTTPServer(('0.0.0.0', 8787), partial(ServerHandler, app=app, directory='/app/frontend/dist'))
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
