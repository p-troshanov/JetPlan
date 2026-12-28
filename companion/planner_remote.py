"""Явно включаемый HTTPS-клиент серверного планировщика и Telegram relay."""
import hashlib
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

KINDS = {'project', 'task', 'goal', 'note', 'decision', 'commitment', 'daily_plan'}
CONFIG = Path(__file__).resolve().parents[1] / 'config/planner-remote.json'


def settings(database=None, token=None):
    if not CONFIG.is_file():
        return None
    value = json.loads(CONFIG.read_text(encoding='utf-8-sig'))
    if not value.get('enabled'):
        return None
    if database is not None and Path(database).resolve() != Path(value['database']).resolve():
        return None
    if token is not None and hashlib.sha256(token.encode()).hexdigest() != value['bot_fingerprint']:
        return None
    if not value['url'].startswith('https://'):
        raise ValueError('Серверный планировщик требует HTTPS')
    return value


def call(config, path, payload, timeout=35):
    request = Request(config['url'].rstrip('/') + path, data=json.dumps(payload).encode(),
                      headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + config['api_key']})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code == 409:
            from companion.memory import RevisionConflict
            raise RevisionConflict('Запись на сервере изменилась; прочитай новую ревизию.') from None
        if error.code == 404:
            raise KeyError('Серверная запись не найдена') from None
        if error.code == 400:
            data = json.loads(error.read())
            raise ValueError(data.get('detail', 'Сервер отклонил операцию')) from None
        raise RuntimeError('Сервер планировщика недоступен; локальная копия не изменена.') from None
    except (URLError, OSError, ValueError):
        raise RuntimeError('Нет связи с сервером планировщика; повтори позже.') from None


def routed(action):
    return isinstance(action, str) and (action.startswith('planning.') or action.split('.')[0] in KINDS)


def sync_projection(config):
    """Read-only локальная проекция для связей и существующего outbox групп.

    Все изменения planning идут на сервер; при недоступности сервера проекция
    не используется для ответов или правок задач.
    """
    from companion.core import Database, dumps
    db = Database(config['database'])
    cursor = db.get_state('planner_projection_cursor', config.get('audit_cursor', 0))
    page = call(config, '/bridge/changes', {'cursor': cursor})
    with db.transaction() as c:
        actual_row = c.execute("SELECT value FROM core_state WHERE key='planner_projection_cursor'").fetchone()
        actual = json.loads(actual_row[0]) if actual_row else config.get('audit_cursor', 0)
        for row in page['items']:
            if row['seq'] <= actual:
                continue
            item = json.loads(row['after_json'])
            if item['kind'] in KINDS:
                c.execute('INSERT INTO domains_entities VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data,source_id=excluded.source_id,revision=excluded.revision,updated_at=excluded.updated_at',
                          (item['id'], item['kind'], dumps(item['data']), item['source_id'], item['revision'], item['created_at'], item['updated_at']))
                c.execute('INSERT INTO domains_audit(entity_id,revision,action,source_id,before_json,after_json,reason,created_at) VALUES(?,?,?,?,?,?,?,?)',
                          tuple(row[k] for k in ['entity_id','revision','action','source_id','before_json','after_json','reason','created_at']))
            actual = row['seq']
        c.execute("INSERT INTO core_state VALUES('planner_projection_cursor',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (dumps(actual),))
