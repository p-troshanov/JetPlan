"""Общая SQLite и устойчивые очереди без сетевых побочных действий."""
from __future__ import annotations

from contextlib import contextmanager, closing, nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from uuid import uuid4


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str = "") -> str:
    return prefix + uuid4().hex


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=15000")
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    @contextmanager
    def transaction(self):
        with self.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            yield connection

    def initialize(self):
        with self.connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS core_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT OR IGNORE INTO core_meta VALUES('schema_version','1');
                CREATE TABLE IF NOT EXISTS core_events(
                    id TEXT PRIMARY KEY, source TEXT NOT NULL, external_id TEXT NOT NULL,
                    text TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    result TEXT, error TEXT, UNIQUE(source,external_id));
                CREATE TABLE IF NOT EXISTS core_outbox(
                    id TEXT PRIMARY KEY, event_id TEXT NOT NULL, destination TEXT NOT NULL,
                    text TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL, sent_at TEXT, error TEXT,
                    UNIQUE(event_id,destination));
                CREATE TABLE IF NOT EXISTS core_state(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            """)

    def get_state(self, key, default=None, *, connection=None):
        with (nullcontext(connection) if connection is not None else self.connection()) as con:
            row = con.execute("SELECT value FROM core_state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_state(self, key, value, *, connection=None):
        with (nullcontext(connection) if connection is not None else self.transaction()) as con:
            con.execute("INSERT INTO core_state VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, dumps(value)))

    def ingest(self, source, external_id, text, payload=None):
        now = utc_now()
        with self.transaction() as connection:
            connection.execute("INSERT OR IGNORE INTO core_events(id,source,external_id,text,payload,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                               (new_id('ev_'), source, str(external_id), text, dumps(payload or {}), now, now))
            row = connection.execute("SELECT * FROM core_events WHERE source=? AND external_id=?", (source, str(external_id))).fetchone()
        return dict(row)

    def claim_event(self):
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM core_events WHERE status='queued' ORDER BY CASE source WHEN 'maintenance' THEN 3 WHEN 'dispatcher' THEN 2 WHEN 'scheduler' THEN 1 ELSE 0 END,created_at,id LIMIT 1").fetchone()
            if row:
                connection.execute("UPDATE core_events SET status='running',updated_at=? WHERE id=?", (utc_now(), row['id']))
        return dict(row) if row else None

    def finish_event(self, event_id, result):
        with self.transaction() as connection:
            connection.execute("UPDATE core_events SET status='done',result=?,error=NULL,updated_at=? WHERE id=?", (dumps(result), utc_now(), event_id))

    def fail_event(self, event_id, error, retry=False):
        with self.transaction() as connection:
            connection.execute("UPDATE core_events SET status=?,error=?,updated_at=? WHERE id=?", ('queued' if retry else 'failed', str(error), utc_now(), event_id))

    def enqueue_reply(self, event_id, destination, text, payload=None, *, connection=None):
        with (nullcontext(connection) if connection is not None else self.transaction()) as connection:
            connection.execute("INSERT OR IGNORE INTO core_outbox(id,event_id,destination,text,payload,created_at) VALUES(?,?,?,?,?,?)",
                               (new_id('out_'), event_id, str(destination), text, dumps(payload or {}), utc_now()))

    def pending_replies(self, limit=20):
        with self.connection() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM core_outbox WHERE status='queued' ORDER BY created_at LIMIT ?", (limit,))]

    def reply_sent(self, reply_id):
        with self.transaction() as connection:
            connection.execute("UPDATE core_outbox SET status='sent',sent_at=?,error=NULL WHERE id=?", (utc_now(), reply_id))

    def reply_failed(self, reply_id, error):
        with self.transaction() as connection:
            connection.execute("UPDATE core_outbox SET attempts=attempts+1,error=? WHERE id=?", (str(error), reply_id))

    def backup(self, destination):
        target = Path(destination).resolve()
        if target == self.path:
            raise ValueError('Путь резервной копии совпадает с исходной базой.')
        target.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as source:
            with closing(sqlite3.connect(target)) as copy:
                source.backup(copy)
        return str(target)

    def save_model_result(self, event_id, result):
        with self.transaction() as connection:
            connection.execute("UPDATE core_events SET status='model_done',result=?,error=NULL,updated_at=? WHERE id=?", (dumps(result), utc_now(), event_id))

    def unfinished_events(self):
        with self.connection() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM core_events WHERE status IN ('running','model_done') ORDER BY created_at")]

    def event(self, event_id):
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM core_events WHERE id=?", (event_id,)).fetchone()
        return dict(row) if row else None
