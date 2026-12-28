"""Shared tasks and their Telegram outbox."""
import time
from uuid import uuid4

from companion.telegram import TelegramError
from datetime import datetime, timezone


class Team:
    def __init__(self, db):
        self.db = db
        with db.connection() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS team_tasks(
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, creator INTEGER NOT NULL,
                    created REAL NOT NULL, completed REAL, completed_by INTEGER,
                    chat_id TEXT, thread_id TEXT);
                CREATE TABLE IF NOT EXISTS team_members(
                    task_id TEXT NOT NULL REFERENCES team_tasks(id),
                    account_id INTEGER NOT NULL REFERENCES web_accounts(id),
                    PRIMARY KEY(task_id, account_id));
                CREATE INDEX IF NOT EXISTS team_members_account ON team_members(account_id);
                CREATE TABLE IF NOT EXISTS team_outbox(
                    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES team_tasks(id),
                    chat_id TEXT NOT NULL, thread_id TEXT, text TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0,
                    sent REAL);
            """)

    def members(self):
        with self.db.connection() as c:
            return [dict(row) for row in c.execute(
                'SELECT CAST(id AS TEXT) AS id,name,username FROM web_accounts ORDER BY name,id'
            )]

    def list(self, account):
        with self.db.connection() as c:
            rows = c.execute("""
                SELECT t.id,t.title,t.created,t.completed,a.name AS completed_by
                FROM team_tasks t JOIN team_members m ON m.task_id=t.id
                LEFT JOIN web_accounts a ON a.id=t.completed_by
                WHERE m.account_id=? ORDER BY t.completed IS NOT NULL,t.created DESC
            """, (account,))
            tasks = [dict(row) for row in rows]
            for task in tasks:
                completed = task.pop('completed')
                task['completed_at'] = datetime.fromtimestamp(completed, timezone.utc).isoformat() if completed is not None else None
                task['participants'] = [row['name'] for row in c.execute("""
                    SELECT a.name FROM team_members m JOIN web_accounts a ON a.id=m.account_id
                    WHERE m.task_id=? ORDER BY a.name,a.id
                """, (task['id'],))]
            return tasks

    def create(self, account, body, destination):
        title = body.get('title')
        raw_members = body.get('participants')
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 500:
            raise ValueError('Укажи название задачи длиной до 500 символов.')
        if not isinstance(raw_members, list) or not 1 <= len(raw_members) <= 100:
            raise ValueError('Выбери участников задачи.')
        if not all(isinstance(item, str) and item.isascii() and item.isdigit() and 1 <= len(item) <= 16 for item in raw_members):
            raise ValueError('Некорректный список участников.')
        members = {int(item) for item in raw_members} | {account}
        if len(members) < 2:
            raise ValueError('Добавь хотя бы одного другого участника.')
        identity = uuid4().hex
        with self.db.transaction() as c:
            known = {row['id'] for row in c.execute('SELECT id FROM web_accounts')}
            if not members <= known:
                raise ValueError('Участник не найден.')
            c.execute('INSERT INTO team_tasks(id,title,creator,created,chat_id,thread_id) VALUES(?,?,?,?,?,?)',
                      (identity, title.strip(), account, time.time(), *destination))
            c.executemany('INSERT INTO team_members VALUES(?,?)', [(identity, member) for member in members])
        return {'id': identity}

    def complete(self, account, identity):
        with self.db.transaction() as c:
            row = c.execute("""
                SELECT t.*,a.name FROM team_tasks t JOIN team_members m ON m.task_id=t.id
                JOIN web_accounts a ON a.id=m.account_id WHERE t.id=? AND m.account_id=?
            """, (identity, account)).fetchone()
            if row is None:
                raise KeyError(identity)
            if row['completed'] is None:
                c.execute('UPDATE team_tasks SET completed=?,completed_by=? WHERE id=?', (time.time(), account, identity))
                destinations = {(str(member['account_id']), None) for member in c.execute(
                    'SELECT account_id FROM team_members WHERE task_id=?', (identity,)
                )}
                if row['chat_id']:
                    destinations.add((row['chat_id'], row['thread_id']))
                text = '✅ JetPlan · Общая задача закрыта\n' + row['title'] + '\nЗакрыл(а): ' + row['name']
                c.executemany('INSERT INTO team_outbox(task_id,chat_id,thread_id,text) VALUES(?,?,?,?)',
                              [(identity, chat, thread, text) for chat, thread in destinations])
        return {'ok': True}

    def deliver(self, telegram):
        with self.db.connection() as c:
            pending = c.execute('SELECT * FROM team_outbox WHERE sent IS NULL AND retry_at<=? ORDER BY id LIMIT 20',
                                (time.time(),)).fetchall()
        for row in pending:
            try:
                options = {'message_thread_id': int(row['thread_id'])} if row['thread_id'] else {}
                telegram.send(row['chat_id'], row['text'], **options)
            except Exception as error:
                delay = min(3600, 10 * 2 ** min(row['attempts'], 9))
                if isinstance(error, TelegramError):
                    delay = max(delay, error.retry_after or 0)
                with self.db.connection() as c:
                    c.execute('UPDATE team_outbox SET attempts=attempts+1,retry_at=? WHERE id=?',
                              (time.time() + delay, row['id']))
            else:
                with self.db.connection() as c:
                    c.execute('UPDATE team_outbox SET sent=? WHERE id=?', (time.time(), row['id']))
