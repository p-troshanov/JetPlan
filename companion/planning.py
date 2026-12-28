"""Локальный задачник поверх Domains: проверки, повторения и точные выборки."""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
import json
import re
from pathlib import PureWindowsPath
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .core import dumps


def initialize(db):
    with db.connection() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS planning_completions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
            source_id TEXT NOT NULL, due_at TEXT, completed_at TEXT NOT NULL,
            snapshot TEXT NOT NULL)''')
        c.execute('''CREATE TABLE IF NOT EXISTS planning_notifications(
            completion_id INTEGER PRIMARY KEY, project_id TEXT NOT NULL,
            chat_id TEXT NOT NULL, thread_id TEXT, text TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
            retry_at REAL NOT NULL DEFAULT 0, error TEXT, sent_at TEXT)''')


def task_defaults(data):
    return {'priority': 2, 'text': data.get('title', ''), 'recurrence_rule': None,
            'timezone': 'Europe/Samara', 'order_index': 0, **data}


def parse_rule(rule):
    """Строгое небольшое подмножество RRULE; неизвестное не игнорируется."""
    if not isinstance(rule, str):
        raise ValueError('recurrence_rule: RRULE-строка.')
    fields = {}
    for part in rule.removeprefix('RRULE:').split(';'):
        key, sep, value = part.partition('=')
        if not sep or key in fields or key not in {'FREQ', 'INTERVAL', 'BYDAY', 'BYMONTHDAY'}:
            raise ValueError('Поддерживаются FREQ, INTERVAL, BYDAY, BYMONTHDAY без повторных ключей.')
        fields[key] = value
    if fields.get('FREQ') not in {'DAILY', 'WEEKLY', 'MONTHLY', 'YEARLY'}:
        raise ValueError('FREQ: DAILY/WEEKLY/MONTHLY/YEARLY.')
    interval = fields.get('INTERVAL', '1')
    if not re.fullmatch(r'[1-9][0-9]{0,3}', interval):
        raise ValueError('INTERVAL: 1..9999.')
    days = fields.get('BYDAY', '').split(',') if 'BYDAY' in fields else []
    if days and (fields['FREQ'] != 'WEEKLY' or len(set(days)) != len(days)
                 or any(d not in DAYS for d in days)):
        raise ValueError('BYDAY: уникальные MO,TU,WE,TH,FR,SA,SU только для WEEKLY.')
    if 'BYMONTHDAY' in fields:
        if fields['FREQ'] != 'MONTHLY' or not re.fullmatch(r'[1-9]|[12][0-9]|3[01]', fields['BYMONTHDAY']):
            raise ValueError('BYMONTHDAY: число от 1 до 31 только для MONTHLY.')
        days = [int(fields['BYMONTHDAY'])]
    return fields['FREQ'], int(interval), days


DAYS = ['MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU']


def next_due(data):
    moment = (datetime.fromisoformat(data['due_at'].replace('Z', '+00:00')).astimezone(ZoneInfo(data['timezone']))
              if data.get('due_at') else datetime.combine(date.fromisoformat(data['due_date']), datetime.min.time(), ZoneInfo(data['timezone'])))
    freq, interval, days = parse_rule(data['recurrence_rule'])
    if freq == 'DAILY':
        result = moment + timedelta(days=interval)
    elif freq == 'WEEKLY':
        if not days:
            result = moment + timedelta(weeks=interval)
        else:
            start = moment.date() - timedelta(days=moment.weekday())
            for delta in range(1, interval * 7 + 8):
                result = moment + timedelta(days=delta)
                weeks = (result.date() - start).days // 7
                if weeks % interval == 0 and DAYS[result.weekday()] in days:
                    break
    else:
        months = interval * (12 if freq == 'YEARLY' else 1)
        index = moment.year * 12 + moment.month - 1 + months
        year, month = divmod(index, 12)
        month += 1
        # Сохраняем исходный день месяца, в т.ч. после короткого февраля.
        anchor = days[0] if freq == 'MONTHLY' and days else data.get('_anchor_day', moment.day)
        result = moment.replace(year=year, month=month, day=min(anchor, calendar.monthrange(year, month)[1]))
    return result.isoformat() if data.get('due_at') else result.date().isoformat()


def validate(c, kind, data, identity):
    if kind == 'project':
        path = data.get('workspace_path')
        if path and not PureWindowsPath(path).is_absolute():
            raise ValueError('workspace_path: абсолютная рабочая папка Windows.')
        chat = data.get('notification_chat_id')
        thread = data.get('notification_thread_id')
        topic = data.get('notification_topic_name')
        if chat is not None and (not isinstance(chat, str) or not re.fullmatch(r'-?[1-9][0-9]{0,15}', chat)):
            raise ValueError('Укажи числовой ID Telegram-чата, например -1001234567890.')
        if thread is not None and (not isinstance(thread, str) or not re.fullmatch(r'[1-9][0-9]{0,10}', thread)):
            raise ValueError('ID темы должен быть положительным целым числом.')
        if (thread or topic) and not chat:
            raise ValueError('Для темы сначала укажи ID чата.')
        if topic and not thread:
            raise ValueError('Тема не найдена. Укажи её ID или выбери известную боту тему.')
        if topic and len(topic) > 128:
            raise ValueError('Название темы: не больше 128 символов.')
        return
    if type(data.get('priority')) is not int or data['priority'] not in {1, 2, 3}:
        raise ValueError('priority: целое число 1..3.')
    if type(data.get('order_index')) is not int or data['order_index'] < 0:
        raise ValueError('order_index: неотрицательное целое.')
    try:
        if not isinstance(data.get('timezone'), str):
            raise ValueError('timezone: имя зоны.')
        ZoneInfo(data['timezone'])
    except ZoneInfoNotFoundError as error:
        raise ValueError('Неизвестный timezone.') from error
    if not (data.get('title') or '').strip() or not (data.get('text') or '').strip():
        raise ValueError('Задаче нужны непустые title и text.')
    if data.get('start_date') is not None:
        start = data['start_date']
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', start):
            raise ValueError('Укажи дату начала в формате ГГГГ-ММ-ДД.')
        date.fromisoformat(start)
        if data.get('due_date') and start > data['due_date']:
            raise ValueError('Начало задачи позже срока выполнения.')
    if data.get('due_date') is not None:
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', data['due_date']):
            raise ValueError('due_date: YYYY-MM-DD, без времени.')
        date.fromisoformat(data['due_date'])
    if data.get('due_date') and data.get('due_at'):
        raise ValueError('Укажи либо due_date, либо due_at, не оба.')
    if data.get('recurrence_rule'):
        parse_rule(data['recurrence_rule'])
        if not (data.get('due_at') or data.get('due_date')):
            raise ValueError('Для периодической задачи нужна первая дата due_date или due_at.')
        next_due(data)  # Проверяем также допустимый диапазон дат.
    seen = {identity} if identity else set()
    parent = data.get('parent_task_id')
    while parent:
        if parent in seen:
            raise ValueError('Циклическая связь подзадач.')
        seen.add(parent)
        row = c.execute('SELECT data FROM domains_entities WHERE id=? AND kind=\'task\'', (parent,)).fetchone()
        if row is None:
            raise ValueError('Неизвестная родительская задача.')
        parent = json.loads(row[0]).get('parent_task_id')


def queue_project_notice(c, data, heading, event_id=None):
    if not data.get('project_id'):
        return
    project = c.execute("SELECT data FROM domains_entities WHERE id=? AND kind='project'",
                        (data.get('project_id'),)).fetchone()
    project = json.loads(project[0]) if project else {}
    if project.get('notification_chat_id') and project.get('status') not in {'archived', 'cancelled'}:
        title = data.get('title', 'Задача')
        text = heading + '\n' + project['title'] + ' · ' + title
        detail = data.get('text', '').strip()
        if detail and detail != title:
            text += '\n\n' + detail[:1600]
        # Положительные ключи зарезервированы за planning_completions.
        if event_id is None:
            event_id = c.execute('SELECT min(0,coalesce(min(completion_id),0))-1 FROM planning_notifications').fetchone()[0]
        c.execute('INSERT INTO planning_notifications(completion_id,project_id,chat_id,thread_id,text) VALUES(?,?,?,?,?)',
                  (event_id, data['project_id'], project['notification_chat_id'],
                   project.get('notification_thread_id'), text[:3400]))


def recurrence_anchor(connection, identity, data):
    row = connection.execute('SELECT after_json FROM domains_audit WHERE entity_id=? ORDER BY seq LIMIT 1', (identity,)).fetchone()
    first = json.loads(row[0])['data'] if row else {}
    if first.get('due_at'):
        day = datetime.fromisoformat(first['due_at'].replace('Z', '+00:00')).astimezone(ZoneInfo(data['timezone'])).day
    elif first.get('due_date'):
        day = date.fromisoformat(first['due_date']).day
    else:
        return data
    return {**data, '_anchor_day': day}


def reschedule(data, following):
    """Сдвигаем обе границы периода на одинаковое число календарных дней."""
    field = 'due_at' if data.get('due_at') else 'due_date'
    patch = {field: following}
    if data.get('start_date'):
        def day(value):
            if field == 'due_date':
                return date.fromisoformat(value)
            return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(ZoneInfo(data['timezone'])).date()
        delta = day(following) - day(data[field])
        patch['start_date'] = (date.fromisoformat(data['start_date']) + delta).isoformat()
    return patch


def advance_series(connection, identity, data, now):
    """Как минимум один шаг от срока, дальше до первого будущего вхождения."""
    series = recurrence_anchor(connection, identity, data)
    zone = ZoneInfo(series['timezone'])
    today = now.astimezone(zone).date()
    timed = bool(series.get('due_at'))
    field = 'due_at' if timed else 'due_date'
    origin = (datetime.fromisoformat(series[field].replace('Z', '+00:00')).astimezone(zone) if timed
              else datetime.combine(date.fromisoformat(series[field]), datetime.min.time(), zone))
    series.setdefault('_anchor_day', origin.day)
    freq, interval, _ = parse_rule(series['recurrence_rule'])
    # Перепрыгиваем полные циклы, оставляя предыдущий для недель с несколькими днями.
    if freq in ('DAILY', 'WEEKLY'):
        period = interval * (7 if freq == 'WEEKLY' else 1)
        cycles = max(0, (today - origin.date()).days // period - 1)
        if cycles:
            base = origin + timedelta(days=cycles * period)
            series[field] = base.isoformat() if timed else base.date().isoformat()
    while True:
        following = next_due(series)
        if (datetime.fromisoformat(following) > now if timed else date.fromisoformat(following) > today):
            return reschedule(data, following)
        series[field] = following


def transition(c, identity, old, data, verb, source_id, now):
    if not old and data['status'] not in {'done', 'archived', 'cancelled'}:
        queue_project_notice(c, data, '📝 Создана задача')
    old_status = old['data']['status'] if old else None
    if old and data['status'] == 'cancelled' and old_status != 'cancelled':
        queue_project_notice(c, data, '🚫 Задача отменена')
    if data['status'] == 'done' and old_status != 'done':
        data['completed_at'] = now
        completion = c.execute('INSERT INTO planning_completions(task_id,source_id,due_at,completed_at,snapshot) VALUES(?,?,?,?,?)',
                               (identity, source_id, data.get('due_at'), now, dumps(data)))
        queue_project_notice(c, data, '✅ Задача выполнена', completion.lastrowid)
        if data.get('recurrence_rule'):
            patch = advance_series(c, identity, data, datetime.fromisoformat(now))
            data = {**data, **patch, 'status': 'active', 'completed_at': None}
    elif old_status == 'done' and data['status'] != 'done':
        data['completed_at'] = None
    return data


def query(domains, operation):
    action = operation['action']
    if action == 'planning.completions':
        with domains.db.connection() as c:
            rows = c.execute('SELECT * FROM planning_completions WHERE task_id=? ORDER BY id DESC LIMIT ?',
                             (operation['id'], domains._limit(operation))).fetchall()
        return {'items': [{**dict(r), 'snapshot': json.loads(r['snapshot'])} for r in rows]}
    if action == 'planning.projects':
        return domains.query({**operation, 'action': 'project.list'})
    if action != 'planning.tasks':
        raise ValueError('Неизвестный planning query.')
    now = operation.get('now') or datetime.now(timezone.utc).isoformat()
    domains._moment(now, 'now')
    boundary = datetime.fromisoformat(now.replace('Z', '+00:00'))
    project_id = operation.get('project_id')
    if operation.get('project'):
        term = operation['project'].strip().casefold().replace('ё', 'е')
        with domains.db.connection() as c:
            projects = [domains._entity(r) for r in c.execute("SELECT * FROM domains_entities WHERE kind='project'")]
        matches = [p for p in projects if term in [v.casefold().replace('ё', 'е') for v in [p['id'], p['data']['title'], *(p['data'].get('aliases') or [])]]]
        if len(matches) != 1:
            raise ValueError('Проект не найден или название неоднозначно; уточни проект.')
        project_id = matches[0]['id']
    with domains.db.connection() as c:
        rows = [domains._entity(r) for r in c.execute("SELECT * FROM domains_entities WHERE kind='task'")]
    selected = []
    for item in rows:
        data = task_defaults(item['data'])
        if project_id and data.get('project_id') != project_id:
            continue
        if not operation.get('include_closed', False) and data['status'] in {'done', 'cancelled', 'archived'}:
            continue
        if 'priority' in operation and data['priority'] != operation['priority']:
            continue
        due = datetime.fromisoformat(data['due_at'].replace('Z', '+00:00')) if data.get('due_at') else None
        day = date.fromisoformat(data['due_date']) if data.get('due_date') else None
        if operation.get('overdue') and not ((due is not None and due < boundary) or
                (day is not None and day < boundary.astimezone(ZoneInfo(data['timezone'])).date())):
            continue
        if operation.get('before'):
            domains._moment(operation['before'], 'before')
            before = datetime.fromisoformat(operation['before'].replace('Z', '+00:00'))
            if not ((due is not None and due <= before) or
                    (day is not None and day <= before.astimezone(ZoneInfo(data['timezone'])).date())):
                continue
        selected.append({**item, 'data': data})
    selected.sort(key=lambda x: (x['data']['priority'],
        deadline_sort(x['data']),
        x['data']['order_index'], x['created_at'], x['id']))
    offset = operation.get('offset', 0)
    if type(offset) is not int or offset < 0:
        raise ValueError('offset: неотрицательное целое.')
    return {'items': selected[offset:offset + domains._limit(operation)], 'total': len(selected)}


def deadline_sort(data):
    if data.get('due_at'):
        return datetime.fromisoformat(data['due_at'].replace('Z', '+00:00')).timestamp()
    if data.get('due_date'):
        # Только ключ сортировки; в БД время для даты не добавляется.
        return datetime.combine(date.fromisoformat(data['due_date']), datetime.min.time(), ZoneInfo(data['timezone'])).timestamp()
    return float('inf')
