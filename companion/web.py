"""Локальный HTTP-адаптер фронтенда Jetplan к Domains. Только loopback."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from urllib.parse import urlsplit, unquote
from uuid import uuid4

PROCESS_VERSION = uuid4().hex
ROLLOVER_ZONE = ZoneInfo('Europe/Samara')
ROLLOVER_KEY = 'web_overdue_rollover'
ROLLOVER_DEFAULT = {'mode': 'off', 'last_day': ''}

from companion.core import Database
from companion.domains import Domains
from companion.memory import RevisionConflict
from companion.scheduler import Scheduler


class LocalPlanner:
    def __init__(self, database):
        db = Database(database)
        db.initialize()
        self.domains = Domains(db)
        self.scheduler = Scheduler(self.domains.db)
        self.lock = threading.RLock()

    def all(self, kind, *, connection=None):
        items, offset = [], 0
        while True:
            page = self.domains.query({'action': kind + '.list', 'limit': 500, 'offset': offset}, connection=connection)
            items.extend(page['items'])
            offset += len(page['items'])
            if offset >= page['total']:
                return items

    def get(self, kind, identity):
        item = self.domains.query({'action': kind + '.get', 'id': identity})['item']
        if not item:
            raise KeyError(identity)
        return item

    def apply(self, kind, verb, identity=None, data=None, revision=None, *, after_write=None):
        operation = {'action': kind + '.' + verb, 'operation_id': 'web_' + uuid4().hex}
        if identity:
            old = self.get(kind, identity)
            if type(revision) is not int or revision != old['revision']:
                raise RevisionConflict('Запись изменилась. Обнови страницу и повтори правку.')
            operation.update(id=identity, expected_revision=revision)
        if data is not None:
            operation['data'] = data
        return self.domains.apply(operation, 'local-web:' + operation['operation_id'], after_write=after_write)

    @staticmethod
    def category(item):
        return {'id': item['id'], 'name': item['data']['title'], 'user_id': 'pasha',
                **{key: item['data'].get(key) for key in ('notification_chat_id', 'notification_thread_id', 'notification_topic_name')},
                'category_type': 'custom', 'revision': item['revision']}

    def reminders(self, identity=None, *, connection=None):
        sql = """SELECT * FROM scheduler_scenarios
                 WHERE (status IN ('scheduled', 'paused', 'running') OR
                        (status = 'completed' AND EXISTS (
                          SELECT 1 FROM scheduler_runs WHERE id = scheduler_scenarios.last_run
                          AND json_extract(result, '$.message_id') IS NOT NULL)))
                 AND json_extract(spec, '$.payload.web_task_id') IS NOT NULL"""
        params = ()
        if identity is not None:
            sql += " AND json_extract(spec, '$.payload.web_task_id') = ?"
            params = (identity,)
        if connection is None:
            with self.domains.db.connection() as conn:
                return self.reminders(identity, connection=conn)
        return [{**dict(row), 'spec': json.loads(row['spec'])}
                for row in connection.execute(sql + " ORDER BY id", params)]

    def reminder_fields(self, identity, *, connection=None, reminders=None):
        if reminders is None:
            reminders = self.reminders(identity, connection=connection)
        return {'reminder_enabled': bool(reminders),
                'reminder_minutes': reminders[0]['spec']['payload'].get('minutes', 0) if reminders else 0}

    def bridge_query(self, operation):
        if operation.get('action') != 'task.get':
            return self.domains.query(operation)
        with self.domains.db.connection() as connection:
            connection.execute('BEGIN')
            result = self.domains.query(operation, connection=connection)
            if result['item']:
                item = result['item']
                item.update(self.reminder_fields(item['id'], connection=connection))
            return result

    def bridge_apply(self, operation, source_id):
        data = operation.get('data')
        reminder_keys = {'reminder_enabled', 'reminder_minutes'}
        if operation.get('action') != 'task.upsert' or not isinstance(data, dict) or not reminder_keys.intersection(data):
            return self.domains.apply(operation, source_id)
        task_operation = {**operation, 'data': {key: value for key, value in data.items() if key not in reminder_keys}}

        def apply_reminder(connection, item):
            current = self.reminder_fields(item['id'], connection=connection)
            enabled = data.get('reminder_enabled', True)
            minutes = data.get('reminder_minutes', current['reminder_minutes'])
            if type(enabled) is not bool or type(minutes) is not int or minutes < 0:
                raise ValueError('Некорректные параметры напоминания')
            if enabled and (not item['data'].get('due_at') or item['data']['status'] in {'done', 'cancelled', 'archived'}):
                raise ValueError('Для напоминания нужны открытая задача, дата и время')
            self.sync_reminder(item, enabled, minutes, connection=connection)
            return {**item, **self.reminder_fields(item['id'], connection=connection)}

        with self.lock:
            return self.domains.apply(task_operation, source_id, fingerprint_operation=operation,
                                      after_write=apply_reminder)

    def task(self, item, projects=None, reminders=None):
        data = item['data']
        project_id = data.get('project_id')
        project = None
        if projects is not None:
            project = projects.get(project_id)
        elif project_id:
            project = self.domains.query({'action': 'project.get', 'id': project_id})['item']
        return {'id': item['id'], 'user_id': 'pasha', 'revision': item['revision'],
                'description': data.get('text') or data['title'],
                'start_date': data.get('start_date'), 'parent_task_id': data.get('parent_task_id'),
                'category_id': data.get('project_id'), 'category': self.category(project) if project else None,
                'due_at': data.get('due_at') or data.get('due_date'), 'due_date': data.get('due_date'),
                'priority': {1: 'high', 2: 'medium', 3: 'low'}.get(data.get('priority', 2), 'medium'),
                'status': {'done': 'completed', 'cancelled': 'cancelled'}.get(data['status'], 'pending'),
                'order_index': data.get('order_index', 0), 'created_at': item['created_at'],
                'recurrence_rule': data.get('recurrence_rule'),
                **self.reminder_fields(item['id'], reminders=reminders)}

    def sync_reminder(self, item, enabled, minutes, *, connection=None, paused=False):
        for reminder in self.reminders(item['id'], connection=connection):
            self.scheduler.cancel(reminder['id'], expected_version=reminder['version'], connection=connection)
        data = item['data']
        if enabled and data['status'] not in {'done', 'cancelled', 'archived'}:
            due = datetime.fromisoformat(data['due_at'].replace('Z', '+00:00')) - timedelta(minutes=minutes)
            reminder = self.scheduler.schedule(kind='once', due_at=due.isoformat(), source_id='local-web:' + item['id'],
                                    payload={'text': data.get('text') or data['title'], 'task_id': item['id'],
                                             'web_task_id': item['id'], 'minutes': minutes}, connection=connection)
            if paused:
                self.scheduler.pause(reminder['id'], expected_version=reminder['version'], connection=connection)

    def skip_occurrence(self, item, revision):
        from companion.planning import advance_series
        data = item['data']
        if not data.get('recurrence_rule') or data['status'] in {'done', 'cancelled', 'archived'}:
            raise ValueError('Пропустить можно только активный повтор.')
        if type(revision) is not int or item['revision'] != revision:
            raise RevisionConflict('Задача изменилась. Обнови список.')
        identity = item['id']
        with self.domains.db.transaction() as conn:
            patch = advance_series(conn, identity, data, datetime.now(ROLLOVER_ZONE))
            updated = self.domains.apply(
                {'action': 'task.upsert', 'id': identity, 'expected_revision': revision,
                 'data': patch, 'reason': 'Пропуск повтора'},
                'local-web:skip:' + uuid4().hex, connection=conn)
            reminders = self.reminders(identity, connection=conn)
            if reminders:
                self.sync_reminder(updated, True, reminders[0]['spec']['payload'].get('minutes', 0),
                                   connection=conn, paused=all(r['status'] == 'paused' for r in reminders))
        return self.task(updated)

    def rollover_settings(self, method, body, *, now=None):
        db = self.domains.db
        if method == 'GET':
            return {'mode': db.get_state(ROLLOVER_KEY, ROLLOVER_DEFAULT)['mode']}
        mode = body.get('mode')
        if mode not in ('off', 'undated', 'today'):
            raise ValueError('Выбери режим переноса задач.')
        today = (now or datetime.now(ROLLOVER_ZONE)).astimezone(ROLLOVER_ZONE).date().isoformat()
        with self.lock, db.transaction() as connection:
            current = db.get_state(ROLLOVER_KEY, ROLLOVER_DEFAULT, connection=connection)
            last_day = today if current['mode'] == 'off' else current['last_day']
            db.set_state(ROLLOVER_KEY, {'mode': mode, 'last_day': last_day}, connection=connection)
        return {'mode': mode}

    def roll_overdue_tasks(self, *, now=None):
        today = (now or datetime.now(ROLLOVER_ZONE)).astimezone(ROLLOVER_ZONE).date()
        day = today.isoformat()
        db = self.domains.db
        settings = db.get_state(ROLLOVER_KEY, ROLLOVER_DEFAULT)
        if settings['mode'] == 'off' or settings['last_day'] >= day:
            return 0
        with self.lock, db.transaction() as connection:
            settings = db.get_state(ROLLOVER_KEY, ROLLOVER_DEFAULT, connection=connection)
            mode = settings['mode']
            if mode == 'off' or settings['last_day'] >= day:
                return 0
            moved = 0
            for task in self.all('task', connection=connection):
                data = task['data']
                if data.get('recurrence_rule') or data['status'] in {'done', 'cancelled', 'archived'}:
                    continue
                moment = (datetime.fromisoformat(data['due_at'].replace('Z', '+00:00')).astimezone(ROLLOVER_ZONE)
                          if data.get('due_at') else None)
                due_day = moment.date().isoformat() if moment else data.get('due_date')
                if not due_day or due_day >= day:
                    continue
                if mode == 'undated':
                    patch = {'due_date': None, 'due_at': None}
                elif moment:
                    patch = {'due_at': datetime.combine(today, moment.timetz()).isoformat(), 'due_date': None}
                else:
                    patch = {'due_date': day, 'due_at': None}
                task_id = task['id']
                reminders = self.reminders(task_id, connection=connection)
                updated = self.domains.apply(
                    {'action': 'task.upsert', 'id': task_id, 'expected_revision': task['revision'],
                     'data': patch, 'reason': 'Автоперенос просроченной задачи'},
                    f'web-rollover:{day}:{task_id}', connection=connection,
                )
                if reminders:
                    self.sync_reminder(updated, bool(patch['due_at']),
                                       reminders[0]['spec']['payload'].get('minutes', 0),
                                       connection=connection,
                                       paused=all(reminder['status'] == 'paused' for reminder in reminders))
                moved += 1
            db.set_state(ROLLOVER_KEY, {'mode': mode, 'last_day': day}, connection=connection)
        return moved

    def reconcile_reminders(self):
        """Синхронизация переноса/завершения через Telegram, без отправки сообщений здесь."""
        with self.lock:
            for reminder in self.reminders():
                identity = reminder['spec']['payload']['web_task_id']
                if reminder['status'] not in {'scheduled', 'completed'}:
                    continue
                item = self.domains.query({'action': 'task.get', 'id': identity})['item']
                data = item['data'] if item else {}
                minutes = reminder['spec']['payload'].get('minutes', 0)
                if data.get('status') in {'done', 'cancelled', 'archived'} or not data.get('due_at'):
                    self.scheduler.cancel(reminder['id'], expected_version=reminder['version'])
                    continue
                wanted = datetime.fromisoformat(data['due_at'].replace('Z', '+00:00')) - timedelta(minutes=minutes)
                actual = datetime.fromisoformat(reminder['spec']['initial_due_at'])
                if wanted != actual or reminder['spec']['payload']['text'] != (data.get('text') or data['title']):
                    self.sync_reminder(item, True, minutes)

    def request(self, method, path, body):
        with self.lock:
            return self._request(method, path, body)

    def _request(self, method, path, body):
        if path == '/api/health' and method == 'GET':
            return {'app': 'pasha-planner', 'status': 'ok'}
        parts = path.strip('/').split('/')
        if path == '/api/auth/me':
            if method not in {'GET', 'PUT'}:
                raise ValueError('Метод не поддерживается')
            return {'id': 'pasha', 'username': 'pasha', 'first_name': 'Паша', 'task_hotkey': body.get('task_hotkey', 'ctrl+q'),
                    'ai_api_key_configured': False, 'stt_api_key_configured': False}
        if len(parts) < 2 or parts[0] != 'api' or parts[1] not in {'tasks', 'categories'}:
            raise KeyError(path)
        kind = 'task' if parts[1] == 'tasks' else 'project'
        identity = unquote(parts[2]) if len(parts) == 3 else None
        if method == 'GET' and identity is None:
            if kind == 'project':
                return [self.category(p) for p in self.all(kind) if p['data']['status'] not in {'archived', 'cancelled'}]
            projects = {p['id']: p for p in self.all('project')}
            reminders = {}
            for reminder in self.reminders():
                task_id = reminder['spec']['payload']['web_task_id']
                reminders.setdefault(task_id, []).append(reminder)
            return [self.task(t, projects, reminders.get(t['id'], []))
                    for t in self.all(kind) if t['data']['status'] != 'archived']
        if kind == 'task' and identity == 'manual-order':
            key = 'web_task_manual_order'
            if method == 'GET':
                return {'task_ids': self.domains.db.get_state(key, [])}
            if method == 'PUT':
                ids = body.get('task_ids')
                if (not isinstance(ids, list) or any(not isinstance(task_id, str) for task_id in ids)
                        or len(ids) != len(set(ids))):
                    raise ValueError('Некорректный список задач')
                active = {task['id'] for task in self.all('task') if task['data']['status'] != 'archived'}
                if not set(ids) <= active:
                    raise RevisionConflict('Список задач изменился. Обнови страницу.')
                self.domains.db.set_state(key, ids)
                return {'task_ids': ids}
            raise ValueError('Метод не поддерживается')
        if kind == 'task' and identity == 'reorder' and method == 'PUT':
            ids, revisions = body.get('task_ids'), body.get('revisions', {})
            if not isinstance(ids, list) or len(ids) != len(set(ids)):
                raise ValueError('Некорректный список задач')
            # Validate the entire batch before applying any ordering change.
            for task_id in ids:
                if revisions.get(task_id) != self.get(kind, task_id)['revision']:
                    raise RevisionConflict('Список изменился. Обнови страницу.')
            for index, task_id in enumerate(ids):
                self.apply(kind, 'upsert', task_id, {'order_index': index}, revisions[task_id])
            return {'ok': True}
        if method == 'DELETE' and identity:
            if kind == 'project' and any(t['data'].get('project_id') == identity and t['data']['status'] != 'archived' for t in self.all('task')):
                raise ValueError('Сначала перенеси задачи из проекта. Удаление проекта с задачами запрещено.')
            result = self.apply(kind, 'archive', identity, revision=body.get('revision'))
            if kind == 'task':
                self.sync_reminder(result, False, 0)
            return {'ok': True}
        if method not in {'POST', 'PUT'} or (method == 'POST' and identity is not None) or (method == 'PUT' and not identity):
            raise ValueError('Метод не поддерживается')
        if kind == 'project':
            name = body.get('name', '').strip()
            if not name:
                raise ValueError('Нужно название проекта')
            normalized = name.casefold().replace('ё', 'е')
            for p in self.all('project'):
                names = [p['data']['title'], *(p['data'].get('aliases') or [])]
                if p['id'] != identity and normalized in [v.casefold().replace('ё', 'е') for v in names]:
                    raise ValueError('Проект с таким названием или алиасом уже существует')
            patch = {'title': name}
            for key in ('notification_chat_id', 'notification_thread_id', 'notification_topic_name'):
                if key in body:
                    value = body[key]
                    if value is not None and not isinstance(value, str):
                        raise ValueError('Параметры Telegram должны быть строками.')
                    patch[key] = value.strip() or None if value is not None else None
            if 'notification_chat_id' in patch and not patch['notification_chat_id']:
                patch.update(notification_thread_id=None, notification_topic_name=None)
            return self.category(self.apply(kind, 'upsert', identity, patch, body.get('revision')))
        old = self.get(kind, identity) if identity else None
        if body.get('skip_occurrence') is True:
            if not old or set(body) - {'skip_occurrence', 'revision', 'calendar_zone'}:
                raise ValueError('Пропуск повтора сохраняется отдельно от других изменений.')
            return self.skip_occurrence(old, body.get('revision'))
        patch = {}
        if 'description' in body:
            text = body['description'].strip()
            if not text:
                raise ValueError('Нужен текст задачи')
            patch.update(title=text.splitlines()[0][:160], text=text)
        for source, dest in [('category_id', 'project_id'), ('order_index', 'order_index'), ('recurrence_rule', 'recurrence_rule')]:
            if source in body:
                patch[dest] = body[source]
        for key in ('start_date', 'parent_task_id'):
            if key in body:
                patch[key] = body[key] or None
        if 'priority' in body:
            if body['priority'] not in {'high', 'medium', 'low'}:
                raise ValueError('Неизвестный приоритет')
            patch['priority'] = {'high': 1, 'medium': 2, 'low': 3}[body['priority']]
        if 'status' in body:
            if body['status'] not in {'pending', 'completed', 'cancelled'}:
                raise ValueError('Неизвестный статус')
            # Preserve paused/in_progress when editing unrelated task fields.
            if not old or body['status'] != self.task(old)['status']:
                patch['status'] = {'pending': 'active', 'completed': 'done', 'cancelled': 'cancelled'}[body['status']]
        if 'due_at' in body or 'due_date' in body:
            due, day = body.get('due_at'), body.get('due_date')
            if due and len(due) == 10:
                day, due = due, None
            patch.update(due_at=due or None, due_date=day or None)
        merged = {**(old['data'] if old else {}), **patch}
        if merged.get('start_date') and merged.get('due_at') and {'start_date', 'due_at'} & patch.keys():
            zone = ZoneInfo(body.get('calendar_zone') or merged.get('timezone') or 'Europe/Samara')
            end = datetime.fromisoformat(merged['due_at'].replace('Z', '+00:00')).astimezone(zone)
            if merged['start_date'] > end.date().isoformat():
                raise ValueError('Начало задачи позже срока выполнения.')
        moving = old and old['data'].get('project_id') != merged.get('project_id')
        parent_id = merged.get('parent_task_id')
        if parent_id:
            parent = self.get('task', parent_id)['data']
            if 'parent_task_id' not in patch and parent['status'] == 'archived':
                patch['parent_task_id'] = None
            elif (parent_id == identity or parent.get('parent_task_id') or parent['status'] == 'archived'
                    or parent.get('project_id') != merged.get('project_id')):
                raise ValueError('Выбери основную задачу из того же проекта.')
        if identity and patch.get('parent_task_id'):
            with self.domains.db.connection() as conn:
                has_children = conn.execute('''SELECT 1 FROM domains_entities WHERE kind='task'
                    AND json_extract(data,'$.parent_task_id')=? AND json_extract(data,'$.status')!='archived' LIMIT 1''',
                    (identity,)).fetchone()
            if has_children:
                raise ValueError('Сначала отвяжи подзадачи от этой задачи.')
        existing = self.reminders(identity) if identity else []
        enabled = body.get('reminder_enabled', bool(existing))
        minutes = body.get('reminder_minutes', existing[0]['spec']['payload'].get('minutes', 0) if existing else 0)
        if type(enabled) is not bool or type(minutes) is not int or minutes < 0:
            raise ValueError('Некорректные параметры напоминания')
        if enabled and not merged.get('due_at'):
            raise ValueError('Для напоминания выбери дату и время')
        if enabled:
            due = datetime.fromisoformat(merged['due_at'].replace('Z', '+00:00'))
            if due.tzinfo is None:
                raise ValueError('Для времени нужен часовой пояс')
        def move_children(conn, item):
            # Проверка версий, перенос и история всей группы — в транзакции родителя.
            rows = conn.execute("""SELECT id, revision, json_extract(data,'$.project_id') FROM domains_entities
                WHERE kind='task' AND json_extract(data,'$.parent_task_id')=?
                AND json_extract(data,'$.status')!='archived'""", (identity,)).fetchall()
            versions = {key: rev for key, rev, _ in rows}
            if versions != body.get('child_revisions', {}):
                raise RevisionConflict('Состав или версии подзадач изменились. Открой задачу заново.')
            detach = set(body.get('detach_children', []))
            if not detach.issubset(versions):
                raise ValueError('Проверь список подзадач.')
            for key, rev, project in rows:
                if project != old['data'].get('project_id'):
                    raise ValueError('Проверь проект подзадачи.')
                changes = {'parent_task_id': None} if key in detach else {'project_id': merged.get('project_id')}
                child = self.domains.apply({'action': 'task.upsert', 'id': key, 'expected_revision': rev,
                    'data': changes}, item['source_id'], connection=conn)
                versions[key] = child['revision']
            if existing or enabled:
                self.sync_reminder(item, enabled, minutes, connection=conn)
            return {**item, 'child_revisions': versions}

        item = self.apply(kind, 'upsert', identity, patch, body.get('revision'),
                          after_write=move_children if moving else None)
        if not moving and (existing or enabled):
            self.sync_reminder(item, enabled, minutes)
        result = self.task(item, reminders=None if enabled else [])
        if moving:
            result['child_revisions'] = item['child_revisions']
        return result


class Handler(SimpleHTTPRequestHandler):
    server_version = 'IsaacLocal/1'

    def __init__(self, *args, planner, directory, **kwargs):
        self.planner = planner
        super().__init__(*args, directory=directory, **kwargs)

    def log_message(self, format, *args):
        pass

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        super().end_headers()

    def trusted(self):
        host = self.headers.get('Host', '')
        allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
        if host not in allowed:
            return False
        origin = self.headers.get('Origin')
        return not origin or origin in {'http://' + h for h in allowed}

    def json(self, status, body):
        raw = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def api(self):
        if not self.trusted():
            return self.json(403, {'detail': 'Разрешён только локальный источник'})
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 <= size <= 1024 * 1024:
                raise ValueError('Запрос слишком большой')
            body = json.loads(self.rfile.read(size)) if size else {}
            if not isinstance(body, dict):
                raise ValueError('Нужен JSON-объект')
            self.json(200, self.planner.request(self.command, urlsplit(self.path).path, body))
        except RevisionConflict as error:
            self.json(409, {'detail': str(error)})
        except KeyError:
            self.json(404, {'detail': 'Запись или метод не найдены'})
        except (ValueError, TypeError, AttributeError) as error:
            self.json(400, {'detail': str(error)})
        except Exception:
            self.json(500, {'detail': 'Ошибка локального задачника'})

    def do_GET(self):
        if urlsplit(self.path).path == '/api/version':
            if not self.trusted():
                return self.json(403, {'detail': 'Разрешён только локальный источник'})
            index = Path(self.directory) / 'index.html'
            import hashlib
            version = hashlib.sha256(index.read_bytes()).hexdigest() if index.exists() else ''
            return self.json(200, {'version': PROCESS_VERSION + version})
        if self.path.startswith('/api/'):
            return self.api()
        if not self.trusted():
            return self.json(403, {'detail': 'Разрешён только локальный источник'})
        # Only compiled, public frontend assets can be served.
        path = urlsplit(self.path).path
        if path in {'/', '/kanban', '/gantt', '/gantt/', '/notes', '/notes/', '/settings', '/about'}:
            self.path = '/index.html'
        elif not path.startswith('/assets/') and path != '/favicon.ico':
            return self.json(404, {'detail': 'Файл не найден'})
        resolved = Path(self.translate_path(self.path)).resolve()
        if not resolved.is_relative_to(Path(self.directory).resolve()) or not resolved.is_file():
            return self.json(404, {'detail': 'Файл не найден'})
        super().do_GET()

    do_POST = api
    do_PUT = api
    do_DELETE = api


def serve(database, directory, port=8787):
    planner = LocalPlanner(database)
    server = ThreadingHTTPServer(('127.0.0.1', port), partial(Handler, planner=planner, directory=str(directory)))
    stop = threading.Event()
    stop_request = Path(database).resolve().parent / 'web.stop.request'
    stop_request.unlink(missing_ok=True)

    def reconcile():
        while not stop.wait(2):
            if stop_request.exists():
                stop_request.unlink(missing_ok=True)
                server.shutdown()
                return
            try:
                planner.reconcile_reminders()
            except Exception:
                # A concurrent edit is retried on the next pass, never sent here.
                pass

    threading.Thread(target=reconcile, daemon=True).start()
    try:
        server.serve_forever()
    finally:
        stop.set()
        server.server_close()


def main():
    # CLI совместимости: локальная копия сайта снята с эксплуатации.
    print('https://jetplan.site')


if __name__ == '__main__':
    main()
