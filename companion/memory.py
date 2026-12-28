"""Выборочная локальная память, ревизии и durable очередь извлечения.

Никаких запусков, сети или LLM при импорте. Контракт: docs/memory.md.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

from .core import Database, dumps, utc_now


class RevisionConflict(ValueError):
    """Снимок устарел: перечитать запись и пересчитать изменение."""


def _hash(value):
    return hashlib.sha256(dumps(value).encode("utf-8")).hexdigest()


class Memory:
    KINDS = {"fact", "preference", "hypothesis", "decision", "summary", "playbook", "document"}
    STATUSES = {"active", "superseded", "archived", "forgotten"}

    def __init__(self, db: Database, root):
        self.db = db
        root = Path(root).resolve()
        self.root = root if root.name == "knowledge" else root / "knowledge"
        self.initialize()

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with self.db.connection() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS memory_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                INSERT OR IGNORE INTO memory_meta VALUES('schema_version','1');
                INSERT OR IGNORE INTO memory_meta VALUES('watermark','0');
                CREATE TABLE IF NOT EXISTS memory_sources(
                    id TEXT PRIMARY KEY,kind TEXT NOT NULL,text TEXT NOT NULL,
                    metadata TEXT NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_entries(
                    key TEXT PRIMARY KEY,title TEXT NOT NULL,text TEXT NOT NULL,
                    kind TEXT NOT NULL,topic TEXT NOT NULL,status TEXT NOT NULL,
                    source_id TEXT NOT NULL,revision INTEGER NOT NULL,path TEXT NOT NULL,
                    metadata TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_revisions(
                    key TEXT NOT NULL,revision INTEGER NOT NULL,snapshot TEXT NOT NULL,
                    PRIMARY KEY(key,revision));
                CREATE TABLE IF NOT EXISTS memory_changes(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,key TEXT NOT NULL,
                    revision INTEGER NOT NULL,action TEXT NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_operations(
                    id TEXT PRIMARY KEY,key TEXT NOT NULL,fingerprint TEXT NOT NULL,result TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_inbox(
                    source_id TEXT PRIMARY KEY,text TEXT NOT NULL,payload TEXT NOT NULL,
                    status TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,
                    error TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_retrievals(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,query TEXT NOT NULL,
                    fragments TEXT NOT NULL,chars INTEGER NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_files(
                    path TEXT PRIMARY KEY,mtime_ns INTEGER NOT NULL,size INTEGER NOT NULL,
                    section_keys TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_consolidations(
                    id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,result TEXT NOT NULL);
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                    key UNINDEXED,title,text,topic,tokenize='unicode61 remove_diacritics 2');
            """)

    def _path(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root) or path.suffix.lower() != ".md":
            raise ValueError("Допустим только Markdown внутри knowledge.")
        return path

    @staticmethod
    def _entry(row):
        if row is None:
            return None
        value = dict(row)
        value["metadata"] = json.loads(value["metadata"])
        return value

    def _source(self, c, source_id, text="", kind="conversation", metadata=None):
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError("Нужен непустой source_id.")
        c.execute("INSERT OR IGNORE INTO memory_sources VALUES(?,?,?,?,?)",
                  (source_id, kind, text, dumps(metadata or {}), utc_now()))

    def add_source(self, source_id, text="", *, kind="conversation", metadata=None):
        """ID источника неизменяемый; повтор не меняет ранее сохранённый текст."""
        with self.db.transaction() as c:
            self._source(c, source_id, text, kind, metadata)
        return self.source(source_id)

    def source(self, source_id):
        with self.db.connection() as c:
            row = c.execute("SELECT * FROM memory_sources WHERE id=?", (source_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["metadata"] = json.loads(result["metadata"])
        return result

    def _put(self, c, key, text, source_id, *, kind="fact", topic="personal", title=None,
             metadata=None, expected_revision=None, status="active", action="remember",
             operation_id=None, path=None):
        if not isinstance(key, str) or not key.strip() or not isinstance(text, str):
            raise ValueError("key и text должны быть строками; key непустой.")
        if (not isinstance(kind, str) or not isinstance(status, str) or
                kind not in self.KINDS or status not in self.STATUSES or status == "forgotten"):
            raise ValueError("Недопустимый kind/status.")
        if title is not None and not isinstance(title, str):
            raise ValueError("title — строка.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError("Нужен source_id.")
        if operation_id is not None and (not isinstance(operation_id, str) or not operation_id):
            raise ValueError("operation_id — непустая строка.")
        if not isinstance(topic, str) or not topic.strip() or not isinstance(metadata or {}, dict):
            raise ValueError("Нужны topic и metadata-объект.")
        if path is not None:
            self._path(path)
        if metadata and (not isinstance(metadata.get("source_ids", []), list) or
                         not all(isinstance(s, str) for s in metadata.get("source_ids", []))):
            raise ValueError("metadata.source_ids — список строк.")
        for field in ("aliases", "tags", "entity_ids"):
            if metadata and (not isinstance(metadata.get(field, []), list) or
                             not all(isinstance(s, str) for s in metadata.get(field, []))):
                raise ValueError(f"metadata.{field} — список строк.")
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
            raise ValueError("expected_revision: неотрицательное целое.")
        old = self._entry(c.execute("SELECT * FROM memory_entries WHERE key=?", (key,)).fetchone())
        payload = dict(key=key, text=text, source_id=source_id, kind=kind, topic=topic, title=title or key,
                       metadata=metadata or {}, status=status, action=action)
        op_id = operation_id or _hash([source_id, key, action])
        fingerprint = _hash(payload)
        done = c.execute("SELECT * FROM memory_operations WHERE id=?", (op_id,)).fetchone()
        if done:
            if done["fingerprint"] != fingerprint:
                raise ValueError("Повтор operation_id с другим содержимым.")
            return json.loads(done["result"])
        actual = old["revision"] if old else 0
        if expected_revision is not None and expected_revision != actual:
            raise RevisionConflict(f"{key}: ожидалась ревизия {expected_revision}, сейчас {actual}")
        self._source(c, source_id)
        now = utc_now()
        meta = dict(metadata or {})
        sources = list(dict.fromkeys((old or {}).get("metadata", {}).get("source_ids", []) + [source_id]))
        meta["source_ids"] = list(dict.fromkeys(sources + meta.get("source_ids", [])))
        value = dict(key=key, title=title or key, text=text, kind=kind, topic=topic,
                     status=status, source_id=source_id, revision=actual + 1,
                     path=path or (old or {}).get("path") or f"records/{_hash(key)}.md",
                     metadata=meta, created_at=(old or {}).get("created_at", now), updated_at=now)
        c.execute("INSERT INTO memory_entries VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
                  "title=excluded.title,text=excluded.text,kind=excluded.kind,topic=excluded.topic,"
                  "status=excluded.status,source_id=excluded.source_id,revision=excluded.revision,"
                  "path=excluded.path,metadata=excluded.metadata,updated_at=excluded.updated_at",
                  tuple(dumps(value[name]) if name == "metadata" else value[name] for name in
                        ("key", "title", "text", "kind", "topic", "status", "source_id", "revision", "path", "metadata", "created_at", "updated_at")))
        c.execute("INSERT INTO memory_revisions VALUES(?,?,?)", (key, value["revision"], dumps(value)))
        c.execute("INSERT INTO memory_changes(key,revision,action,created_at) VALUES(?,?,?,?)",
                  (key, value["revision"], action, now))
        c.execute("DELETE FROM memory_fts WHERE key=?", (key,))
        indexed_title = " ".join([value["title"]] + meta.get("aliases", []) + meta.get("tags", []))
        c.execute("INSERT INTO memory_fts VALUES(?,?,?,?)", (key, indexed_title.replace("ё", "е").replace("Ё", "Е"),
                                                           text.replace("ё", "е").replace("Ё", "Е"), topic))
        c.execute("INSERT INTO memory_operations VALUES(?,?,?,?)", (op_id, key, fingerprint, dumps(value)))
        return value

    def remember(self, key, text, source_id, *, kind="fact", topic="personal", title=None,
                 metadata=None, expected_revision=None, operation_id=None):
        if key.startswith("file:"):
            raise ValueError("file: зарезервирован для Markdown-индекса.")
        with self.db.transaction() as c:
            result = self._put(c, key, text, source_id, kind=kind, topic=topic, title=title,
                               metadata=metadata, expected_revision=expected_revision, operation_id=operation_id)
        self.flush_files([key])
        return result

    def read(self, key, *, revision=None):
        """Точечная запись либо её историческая ревизия; None, если её нет."""
        with self.db.connection() as c:
            if revision is not None:
                row = c.execute("SELECT snapshot FROM memory_revisions WHERE key=? AND revision=?", (key, revision)).fetchone()
                return json.loads(row[0]) if row else None
            return self._entry(c.execute("SELECT * FROM memory_entries WHERE key=?", (key,)).fetchone())

    def read_file(self, relative, *, max_chars=8000):
        if type(max_chars) is not int or max_chars < 0:
            raise ValueError("max_chars должен быть неотрицательным целым.")
        path = self._path(relative)
        with path.open(encoding="utf-8-sig") as stream:
            return stream.read(max_chars)

    def revisions(self, key):
        with self.db.connection() as c:
            return [json.loads(r[0]) for r in c.execute("SELECT snapshot FROM memory_revisions WHERE key=? ORDER BY revision", (key,))]

    def _change(self, c, key, action, source_id, expected_revision=None, revision=None, operation_id=None, **updates):
        operation_id = operation_id or _hash([source_id, key, action, revision])
        done = c.execute("SELECT result FROM memory_operations WHERE id=?", (operation_id,)).fetchone()
        if done:
            return json.loads(done[0])
        old = self._entry(c.execute("SELECT * FROM memory_entries WHERE key=?", (key,)).fetchone())
        if not old or old["status"] == "forgotten":
            raise KeyError(key)
        if key.startswith("file:"):
            raise ValueError("Изменяйте исходный Markdown и вызывайте sync_files().")
        base = old
        if action == "restore":
            row = c.execute("SELECT snapshot FROM memory_revisions WHERE key=? AND revision=?", (key, revision)).fetchone()
            if row is None:
                raise KeyError((key, revision))
            base = json.loads(row[0])
        values = {k: base[k] for k in ("text", "kind", "topic", "title", "metadata", "status")}
        values.update(updates)
        if action == "archive":
            values["status"] = "archived"
        return self._put(c, key, source_id=source_id, expected_revision=expected_revision,
                         action=action, operation_id=operation_id, **values)

    def archive(self, key, source_id, *, expected_revision=None):
        with self.db.transaction() as c:
            result = self._change(c, key, "archive", source_id, expected_revision)
        self.flush_files([key])
        return result

    def restore(self, key, revision, source_id, *, expected_revision=None):
        with self.db.transaction() as c:
            result = self._change(c, key, "restore", source_id, expected_revision, revision)
        self.flush_files([key])
        return result

    def forget(self, key, source_id, *, expected_revision=None):
        """Логическое удаление содержания и его ревизий, не forensic secure erase SQLite."""
        self._forget(key, source_id, expected_revision=expected_revision)
        self.flush_files([key])
        return self.read(key)

    def _forget(self, key, source_id, *, expected_revision=None):
        if key.startswith("file:"):
            raise ValueError("Для файла сначала явно удалите/исправьте исходный Markdown.")
        with self.db.transaction() as c:
            old = self._entry(c.execute("SELECT * FROM memory_entries WHERE key=?", (key,)).fetchone())
            if old is None or old["status"] == "forgotten":
                return old
            if expected_revision is not None and expected_revision != old["revision"]:
                raise RevisionConflict(key)
            c.execute("DELETE FROM memory_revisions WHERE key=?", (key,))
            c.execute("DELETE FROM memory_operations WHERE key=?", (key,))
            c.execute("DELETE FROM memory_fts WHERE key=?", (key,))
            c.execute("DELETE FROM memory_retrievals")
            c.execute("DELETE FROM memory_consolidations")
            for sid in old["metadata"].get("source_ids", [old["source_id"]]):
                c.execute("UPDATE memory_sources SET text='',metadata='{}' WHERE id=?", (sid,))
                c.execute("UPDATE memory_inbox SET text='',payload='{}',status='skipped',error=NULL WHERE source_id=?", (sid,))
            c.execute("UPDATE memory_entries SET text='',title='',metadata='{}',status='forgotten',source_id=?,revision=revision+1,updated_at=? WHERE key=?",
                      (source_id, utc_now(), key))
            c.execute("INSERT INTO memory_changes(key,revision,action,created_at) VALUES(?,?,'forget',?)", (key, old["revision"] + 1, utc_now()))

    def flush_files(self, keys=None):
        """Восстановимые Markdown-представления из БД. Блокировка writer до os.replace."""
        with self.db.transaction() as c:
            sql = "SELECT * FROM memory_entries WHERE key NOT LIKE 'file:%'"
            args = []
            if keys is not None:
                keys = list(dict.fromkeys(keys))
                if not keys:
                    return
                sql += " AND key IN (" + ",".join("?" for _ in keys) + ")"
                args = keys
            for row in c.execute(sql, args):
                record = self._entry(row)
                path = self._path(record["path"])
                archive = self._path(f"archive/records/{_hash(record['key'])}.md")
                if record["status"] == "forgotten":
                    path.unlink(missing_ok=True)
                    archive.unlink(missing_ok=True)
                    continue
                target = archive if record["status"] in {"archived", "superseded"} else path
                other = path if target == archive else archive
                target.parent.mkdir(parents=True, exist_ok=True)
                content = (f"# {record['title']}\n\n" +
                           f"<!-- companion {dumps({k: record[k] for k in ('key','revision','kind','topic','status','source_id','updated_at','metadata')})} -->\n\n" + record["text"] + "\n")
                if not target.exists() or target.read_text(encoding="utf-8") != content:
                    temporary = target.with_suffix(".md.tmp")
                    temporary.write_text(content, encoding="utf-8")
                    os.replace(temporary, target)
                other.unlink(missing_ok=True)
            self._refresh_profile(c)

    def refresh_profile(self):
        """Единое представление активных личных фактов; без LLM и новых фактов."""
        with self.db.transaction() as c:
            return self._refresh_profile(c)

    def _refresh_profile(self, c):
        rows = c.execute("SELECT key,text,kind,source_id,revision,path FROM memory_entries "
                         "WHERE key LIKE 'personal/%' AND status='active' "
                         "AND kind IN ('fact','preference') ORDER BY "
                         "CASE WHEN key='personal/preferred_address' THEN 0 "
                         "WHEN key LIKE 'personal/communication/%' THEN 2 ELSE 1 END,key").fetchall()
        signature = _hash([dict(row) for row in rows])
        old = c.execute("SELECT value FROM memory_meta WHERE key='profile_signature'").fetchone()
        version = c.execute("SELECT value FROM memory_meta WHERE key='profile_revision'").fetchone()
        revision = int(version[0]) if version else 0
        changed = old is None or old[0] != signature
        if changed:
            revision += 1
        lines = ['# Обо мне', '', '<!-- companion-generated-profile-v1 -->', '',
                 'Актуальные сведения из памяти. Исправления в разговоре обновляют этот файл автоматически.',
                 'Здесь только активные личные факты и предпочтения; гипотезы и технические задания не включены.',
                 '', f'Ревизия сводки: {revision}.', '']
        for kind, heading in [('fact', 'Подтверждённые сведения'), ('preference', 'Как со мной общаться')]:
            selected = [row for row in rows if (row['kind'] == 'preference' or row['key'].startswith('personal/communication/')) == (kind == 'preference')]
            lines.extend(['## ' + heading, ''])
            if not selected:
                lines.extend(['Пока нет отдельных подтверждённых записей.', ''])
            for row in selected:
                text = re.split(r'\s+Источник(?:и)?:\s', row['text'], maxsplit=1)[0].strip()
                lines.extend([text, '', f"Источник: [{row['key']}, ревизия {row['revision']}](../{row['path']}); {row['source_id']}.", ''])
        content = '\n'.join(lines)
        target = self._path('personal/profile.md')
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.read_text(encoding='utf-8') != content:
            if target.exists() and '<!-- companion-generated-profile-v1 -->' not in target.read_text(encoding='utf-8'):
                backup = self.root.parent / 'data/backups/profile-before-auto.md'
                backup.parent.mkdir(parents=True, exist_ok=True)
                if not backup.exists():
                    backup.write_bytes(target.read_bytes())
            temporary = target.with_suffix('.md.tmp')
            temporary.write_text(content, encoding='utf-8')
            os.replace(temporary, target)
        if changed:
            for key, value in [('profile_signature', signature), ('profile_revision', str(revision))]:
                c.execute('INSERT INTO memory_meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, value))
        return {'path': str(target), 'revision': revision, 'facts': len(rows), 'changed': changed}

    def sync_files(self, *, force=False):
        """Инкрементально индексировать внешние Markdown по разделам; не менять оригиналы."""
        seen = set()
        existing_paths = set()
        changed = 0
        read_files = 0
        for path in sorted(self.root.rglob("*.md")):
            relative = path.relative_to(self.root).as_posix()
            if relative.startswith(("records/", "archive/records/")):
                continue
            if relative == 'personal/profile.md' and '<!-- companion-generated-profile-v1 -->' in path.read_text(encoding='utf-8-sig'):
                # Производная сводка не индексируется как новый независимый источник.
                continue
            path = self._path(relative)
            existing_paths.add(relative)
            stat = path.stat()
            with self.db.connection() as c:
                cached = c.execute("SELECT * FROM memory_files WHERE path=?", (relative,)).fetchone()
            if not force and cached and cached["mtime_ns"] == stat.st_mtime_ns and cached["size"] == stat.st_size:
                seen.update(json.loads(cached["section_keys"]))
                continue
            body = path.read_text(encoding="utf-8-sig")
            read_files += 1
            # Номер раздела стабилен до структурного редактирования заголовков.
            sections = re.split(r"(?m)(?=^#{1,6} )", body)
            section_keys = []
            with self.db.transaction() as c:
                for number, section in enumerate(s for s in sections if s.strip()):
                    key = f"file:{relative}#{number}"
                    seen.add(key)
                    section_keys.append(key)
                    old = self._entry(c.execute("SELECT * FROM memory_entries WHERE key=?", (key,)).fetchone())
                    status = "archived" if relative.startswith("archive/") else "active"
                    if old and old["text"] == section and old["status"] == status:
                        continue
                    sid = f"file:{relative}:{_hash(section)}"
                    self._source(c, sid, section, "document", {"path": relative, "owner_instruction": False})
                    self._put(c, key, section, sid, kind="document", topic=relative.split("/")[0],
                              title=section.splitlines()[0].lstrip("# "), status=status, path=relative,
                              operation_id=_hash([key, (old or {}).get("revision", 0), sid]),
                              metadata={"external": True, "owner_instruction": False})
                    changed += 1
                c.execute("INSERT INTO memory_files VALUES(?,?,?,?) ON CONFLICT(path) DO UPDATE SET mtime_ns=excluded.mtime_ns,size=excluded.size,section_keys=excluded.section_keys",
                          (relative, stat.st_mtime_ns, stat.st_size, dumps(section_keys)))
        with self.db.transaction() as c:
            for row in c.execute("SELECT * FROM memory_entries WHERE key LIKE 'file:%' AND status='active'").fetchall():
                if row["key"] not in seen:
                    self._put(c, row["key"], row["text"], row["source_id"], kind="document", topic=row["topic"],
                              title=row["title"], status="archived", path=row["path"], metadata=json.loads(row["metadata"]),
                              operation_id=_hash([row["key"], row["revision"], "missing"]), action="missing_file")
                    changed += 1
            for row in c.execute("SELECT path FROM memory_files").fetchall():
                if row["path"] not in existing_paths:
                    c.execute("DELETE FROM memory_files WHERE path=?", (row["path"],))
        return {"changed": changed, "sections": len(seen), "read_files": read_files}

    def search(self, query, limit=5, *, topic=None, kind=None, status="active", source_id=None,
               after=None, before=None, tags=None, entity_id=None):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit: 1..100")
        tokens = re.findall(r"[^\W_]+", str(query).casefold().replace("ё", "е"), flags=re.UNICODE)[:24]
        filters, args = [], []
        for name, value in (("topic", topic), ("kind", kind), ("status", status)):
            if value is not None:
                filters.append(f"e.{name}=?")
                args.append(value)
        if source_id is not None:
            filters.append("(e.source_id=? OR EXISTS (SELECT 1 FROM json_each(e.metadata,'$.source_ids') WHERE value=?))")
            args.extend([source_id, source_id])
        if tags is not None:
            if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
                raise ValueError("tags — список строк.")
            for tag in tags:
                filters.append("EXISTS (SELECT 1 FROM json_each(e.metadata,'$.tags') WHERE value=?)")
                args.append(tag)
        if entity_id is not None:
            filters.append("EXISTS (SELECT 1 FROM json_each(e.metadata,'$.entity_ids') WHERE value=?)")
            args.append(entity_id)
        if after:
            filters.append("e.updated_at>=?")
            args.append(after)
        if before:
            filters.append("e.updated_at<=?")
            args.append(before)
        where = " AND ".join(filters) or "1"
        with self.db.connection() as c:
            if tokens:
                match = " OR ".join('"' + token + '"*' for token in tokens)
                rows = c.execute("SELECT e.*,snippet(memory_fts,2,'[',']',' … ',30) AS snippet "
                                 "FROM memory_fts JOIN memory_entries e ON e.key=memory_fts.key "
                                 f"WHERE memory_fts MATCH ? AND {where} ORDER BY bm25(memory_fts),e.updated_at DESC LIMIT ?",
                                 [match] + args + [limit]).fetchall()
            else:
                rows = c.execute(f"SELECT e.*,substr(e.text,1,240) AS snippet FROM memory_entries e WHERE {where} ORDER BY e.updated_at DESC LIMIT ?", args + [limit]).fetchall()
        return [self._entry(row) for row in rows]

    def build_context(self, query, max_chars=8000):
        """Возвращает строку; журнал retrieval_report() показывает реально выбранные фрагменты."""
        if type(max_chars) is not int or max_chars < 0:
            raise ValueError("max_chars должен быть неотрицательным целым.")
        chunks, fragments = [], []
        used = 0

        def add(label, content, reason, cap):
            nonlocal used
            room = max_chars - used
            prefix = ("\n\n" if chunks else "") + f"[{label}; {reason}]\n"
            if room <= len(prefix):
                return
            value = prefix + content[:min(cap, room - len(prefix))]
            chunks.append(value)
            used += len(value)
            fragments.append({"source": label, "reason": reason, "chars": len(value)})

        for relative in ("INDEX.md", "personal/profile.md", "personal/communication.md", "now.md"):
            if self._path(relative).is_file():
                add(relative, self.read_file(relative, max_chars=900), "стартовая карта", 900)
        for hit in self.search(query, limit=8):
            add(f"{hit['key']} rev={hit['revision']} source={hit['source_id']}", hit["snippet"], "поиск", 1000)
        with self.db.transaction() as c:
            c.execute("INSERT INTO memory_retrievals(query,fragments,chars,created_at) VALUES(?,?,?,?)",
                      (str(query), dumps(fragments), used, utc_now()))
        return "".join(chunks)

    def retrieval_report(self):
        with self.db.connection() as c:
            row = c.execute("SELECT * FROM memory_retrievals ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return None
        value = dict(row)
        value["fragments"] = json.loads(value["fragments"])
        return value

    def capture(self, source_id, text, payload=None, *, do_not_remember=False):
        """Вызывать до модели; opt-out не сохраняет текст или payload в этой подсистеме."""
        if not isinstance(text, str) or not isinstance(payload or {}, dict):
            raise ValueError("text — строка, payload — объект.")
        now = utc_now()
        with self.db.transaction() as c:
            self._source(c, source_id, "" if do_not_remember else text)
            c.execute("INSERT OR IGNORE INTO memory_inbox(source_id,text,payload,status,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                      (source_id, "" if do_not_remember else text, dumps({} if do_not_remember else payload or {}),
                       "skipped" if do_not_remember else "pending", now, now))
            if do_not_remember:
                c.execute("UPDATE memory_inbox SET text='',payload='{}',status='skipped',updated_at=? WHERE source_id=?", (now, source_id))
                c.execute("UPDATE memory_sources SET text='',metadata='{}' WHERE id=?", (source_id,))
        return self.capture_status(source_id)

    def capture_status(self, source_id):
        with self.db.connection() as c:
            row = c.execute("SELECT * FROM memory_inbox WHERE source_id=?", (source_id,)).fetchone()
        if row is None:
            return None
        value = dict(row)
        value["payload"] = json.loads(value["payload"])
        return value

    def pending_captures(self, limit=20):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit: 1..100")
        with self.db.connection() as c:
            rows = c.execute("SELECT source_id FROM memory_inbox WHERE status IN ('pending','failed') ORDER BY created_at,source_id LIMIT ?", (limit,)).fetchall()
        return [self.capture_status(r[0]) for r in rows]

    def fail_capture(self, source_id, error):
        with self.db.transaction() as c:
            c.execute("UPDATE memory_inbox SET status='failed',attempts=attempts+1,error=?,updated_at=? WHERE source_id=? AND status IN ('pending','failed')", (str(error), utc_now(), source_id))

    def process_capture(self, source_id, items):
        """items=None = модель пропустила память: оставить pending; [] = явно проверено."""
        result = self._process_capture(source_id, items)
        self.flush_files([entry["key"] for entry in result["applied"]])
        return result

    def _process_capture(self, source_id, items):
        if items is None:
            capture = self.capture_status(source_id)
            if capture is None:
                raise KeyError(source_id)
            return {"status": capture["status"], "applied": []}
        if not isinstance(items, list):
            raise ValueError("items — список или None.")
        with self.db.transaction() as c:
            capture = c.execute("SELECT * FROM memory_inbox WHERE source_id=?", (source_id,)).fetchone()
            if capture is None:
                raise KeyError(source_id)
            if capture["status"] == "skipped":
                return {"status": "skipped", "applied": []}
            if capture["status"] == "done":
                entries = c.execute("SELECT * FROM memory_entries e WHERE e.source_id=? OR EXISTS (SELECT 1 FROM json_each(e.metadata,'$.source_ids') WHERE value=?)", (source_id, source_id)).fetchall()
                return {"status": "done", "applied": [self._entry(row) for row in entries]}
            applied = []
            for item in items:
                allowed = {"key", "text", "kind", "topic", "title", "metadata", "expected_revision", "operation_id"}
                if (not isinstance(item, dict) or set(item) - allowed or
                        not isinstance(item.get("key"), str) or "text" not in item or item["key"].startswith("file:")):
                    raise ValueError("Некорректное изменение памяти.")
                applied.append(self._put(c, source_id=source_id, **item))
            c.execute("UPDATE memory_inbox SET status='done',attempts=attempts+1,error=NULL,updated_at=? WHERE source_id=?", (utc_now(), source_id))
        return {"status": "done", "applied": applied}

    def consolidation_batch(self, limit=100):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("limit: 1..1000")
        with self.db.transaction() as c:
            watermark = int(c.execute("SELECT value FROM memory_meta WHERE key='watermark'").fetchone()[0])
            changes = [dict(r) for r in c.execute("SELECT * FROM memory_changes WHERE seq>? ORDER BY seq LIMIT ?", (watermark, limit))]
            entries = [self._entry(c.execute("SELECT * FROM memory_entries WHERE key=?", (key,)).fetchone()) for key in dict.fromkeys(r["key"] for r in changes)]
        return {"watermark": watermark, "through": changes[-1]["seq"] if changes else watermark,
                "changes": changes, "entries": entries}

    def consolidate(self, batch, operations, source_id):
        """Атомарные remember/archive/restore/supersede; watermark только при успехе."""
        result = self._consolidate(batch, operations, source_id)
        self.flush_files([entry["key"] for entry in result["applied"]])
        return result

    def _consolidate(self, batch, operations, source_id):
        if not isinstance(operations, list):
            raise ValueError("operations — список.")
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError("Нужен source_id.")
        run_id = _hash([source_id, batch["watermark"], batch["through"]])
        fingerprint = _hash([batch, operations])
        with self.db.transaction() as c:
            receipt = c.execute("SELECT * FROM memory_consolidations WHERE id=?", (run_id,)).fetchone()
            if receipt:
                if receipt["fingerprint"] != fingerprint:
                    raise ValueError("Этот прогон уже завершён с другим содержимым.")
                return json.loads(receipt["result"])
            current = int(c.execute("SELECT value FROM memory_meta WHERE key='watermark'").fetchone()[0])
            if current != batch["watermark"]:
                raise RevisionConflict("Watermark изменился.")
            maximum = c.execute("SELECT COALESCE(MAX(seq),0) FROM memory_changes").fetchone()[0]
            if not current <= batch["through"] <= maximum:
                raise ValueError("Некорректный through.")
            for entry in batch["entries"]:
                row = c.execute("SELECT revision FROM memory_entries WHERE key=?", (entry["key"],)).fetchone()
                if row is None or row[0] != entry["revision"]:
                    raise RevisionConflict(entry["key"])
            applied = []
            for number, op in enumerate(operations):
                if not isinstance(op, dict) or not isinstance(op.get("action"), str):
                    raise ValueError("Изменение — объект с action-строкой.")
                op = dict(op)
                action = op.pop("action")
                allowed = {
                    "remember": {"key", "text", "kind", "topic", "title", "metadata", "expected_revision"},
                    "archive": {"key", "expected_revision"},
                    "restore": {"key", "revision", "expected_revision"},
                    "supersede": {"key", "metadata", "expected_revision"},
                }
                if action not in allowed or set(op) - allowed[action] or "key" not in op:
                    raise ValueError("Неизвестный action или поля изменения.")
                if action == "remember" and "text" not in op or action == "restore" and "revision" not in op:
                    raise ValueError("Не хватает обязательного поля изменения.")
                op_id = _hash([source_id, batch["watermark"], batch["through"], number])
                if "expected_revision" not in op:
                    raise ValueError("Каждое изменение требует expected_revision (0 для нового).")
                if not isinstance(action, str):
                    raise ValueError("action — строка.")
                if action == "remember":
                    if op.get("key", "").startswith("file:"):
                        raise ValueError("Нельзя изменять файловый индекс.")
                    applied.append(self._put(c, source_id=source_id, operation_id=op_id, **op))
                elif action in {"archive", "restore", "supersede"}:
                    if action == "supersede":
                        op["status"] = "superseded"
                    applied.append(self._change(c, action=action, source_id=source_id, operation_id=op_id, **op))
                else:
                    raise ValueError(f"Неизвестный action {action}")
            c.execute("UPDATE memory_meta SET value=? WHERE key='watermark'", (str(batch["through"]),))
            result = {"watermark": batch["through"], "applied": applied}
            c.execute("INSERT INTO memory_consolidations VALUES(?,?,?)", (run_id, fingerprint, dumps(result)))
        return result
