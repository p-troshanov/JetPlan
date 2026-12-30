"""Private notes live in the signed-in user's workspace, outside shared projects."""
import json
import re
from time import time_ns
from urllib.parse import urlsplit
from uuid import uuid4

from companion.memory import RevisionConflict


def fields(body):
    html = body['html'].strip()
    if not html or len(html) > 100000:
        raise ValueError('Текст должен содержать от 1 до 100 000 символов с разметкой.')
    source = body.get('source', '').strip()
    if source:
        url = urlsplit(source)
        if (len(source) > 4096 or url.scheme not in ('http', 'https') or not url.hostname
                or url.username is not None or re.search(r'[\s\\\x00-\x1f]', source)):
            raise ValueError('Проверь ссылку на первоисточник.')
        _ = url.port
    tags = body.get('tags', [])
    if not isinstance(tags, list) or len(tags) > 20 or any(
            not isinstance(t, str) or not 1 <= len(t.strip()) <= 40 for t in tags):
        raise ValueError('Можно добавить до 20 тегов по 40 символов.')
    return html, source, json.dumps(tags), int(body.get('favorite') is True)


def unpack(row):
    return {**dict(row), 'tags': json.loads(row['tags']), 'favorite': bool(row['favorite'])}


def request(planner, method, path, body):
    match = re.fullmatch(r'/api/notes(?:/([a-f0-9]{32}))?', path)
    if not match:
        raise KeyError(path)
    key = match.group(1)
    with planner.domains.db.connection() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS notes(
            id TEXT PRIMARY KEY, html TEXT NOT NULL, source TEXT NOT NULL,
            tags TEXT NOT NULL, favorite INTEGER NOT NULL, updated INTEGER NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1)''')
        now = time_ns() // 1000000
        if not key and method == 'GET':
            return [unpack(r) for r in db.execute('SELECT * FROM notes ORDER BY favorite DESC, updated DESC')]
        if not key and method == 'POST':
            key = uuid4().hex
            db.execute('INSERT INTO notes(id,html,source,tags,favorite,updated) VALUES(?,?,?,?,?,?)',
                       (key, *fields(body), now))
        elif key and method in ('PUT', 'DELETE'):
            where = (key, body.get('revision'))
            if method == 'DELETE':
                cursor = db.execute('DELETE FROM notes WHERE id=? AND revision=?', where)
            else:
                cursor = db.execute('''UPDATE notes SET html=?,source=?,tags=?,favorite=?,updated=?,
                                     revision=revision+1 WHERE id=? AND revision=?''',
                                    (*fields(body), now, *where))
            if not cursor.rowcount:
                raise RevisionConflict('Заметка изменилась на другом устройстве. Скопируй правки и обнови страницу.')
            if method == 'DELETE':
                return {'ok': True}
        else:
            raise KeyError(path)
        return unpack(db.execute('SELECT * FROM notes WHERE id=?', (key,)).fetchone())
