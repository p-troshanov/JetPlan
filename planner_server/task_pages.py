"""Постраничная выдача уже доступных пользователю задач списка."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PAGE_SIZE = 50


def task_page(tasks, order, body):
    offset = body.get('offset', 0)
    if type(offset) is not int or offset < 0 or offset % PAGE_SIZE:
        raise ValueError('Некорректная позиция списка')
    try:
        zone = ZoneInfo(body.get('zone') or 'UTC')
    except ZoneInfoNotFoundError:
        zone = timezone.utc
    now = datetime.now(zone)
    today = now.date().isoformat()
    filters = body.get('filters', {})
    query = filters.get('searchQuery', '').strip().lower()
    status = filters.get('selectedStatus', 'pending')
    # В списке «Закрытые» объединяют выполненные и отменённые.
    statuses = {'completed', 'cancelled'} if status == 'completed' else {status}
    active = {task['id'] for task in tasks}
    order = [key for key in order if key in active]
    ranks = {key: i for i, key in enumerate(order)}
    weights = {'high': 3, 'medium': 2, 'low': 1}
    children = {}
    for task in tasks:
        if task.get('parent_task_id'):
            children.setdefault(task['parent_task_id'], []).append(task)
    board = body.get('view') == 'kanban'
    mode = body.get('mode', 'priority')
    week = {(now.date() + timedelta(days=n)).isoformat() for n in range(-1, 5)}
    rows = []
    for task in tasks:
        if status != 'all' and task['status'] not in statuses:
            continue
        if filters.get('selectedCategoryId') and task.get('category_id') != filters['selectedCategoryId']:
            continue
        if filters.get('selectedPriority') and task['priority'] != filters['selectedPriority']:
            continue
        if query and query not in task['description'].lower():
            continue
        due = task.get('due_at')
        source = due or task.get('created_at')
        try:
            stamp = datetime.fromisoformat(source.replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=zone)
            day = stamp.astimezone(zone).date().isoformat() if due else ''
            timestamp = stamp.timestamp()
        except (ValueError, AttributeError, OverflowError):
            day, timestamp = '', 0
        if filters.get('showOnlyOverdue'):
            if not due or task['status'] in {'completed', 'cancelled'}:
                continue
            if (task['due_date'] >= today if task.get('due_date') else timestamp >= now.timestamp()):
                continue
        elif filters.get('hideFutureTasks', True) and day > today and (task.get('start_date') or day) > today:
            continue
        if filters.get('selectedDate') and day != filters['selectedDate']:
            continue
        key = (ranks.get(task['id'], len(ranks)), not due, -timestamp, -weights.get(task['priority'], 0))
        column = ''
        if board:
            if mode == 'category':
                column = 'category:' + str(task.get('category_id') or 'none')
            elif mode == 'date':
                column = 'date:' + (day if day in week else 'outside' if due else 'none')
            else:
                column = 'priority:' + task['priority']
        rows.append((key, task, column))
    rows.sort(key=lambda entry: entry[0])
    # На доске каждая подзадача занимает собственное место на странице.
    matched = set() if board else {task['id'] for _, task, _ in rows}
    counts = {}
    positions = {}
    items = []
    for _, task, column in rows:
        if board:
            positions[task['id']] = counts.get(column, 0)
            counts[column] = positions[task['id']] + 1
        if task.get('parent_task_id') in matched:
            continue
        if task['id'] in children:
            task = dict(task, subtasks=children[task['id']])
        items.append(task)
    if board:
        # Сначала по первой карточке каждой колонки, затем по второй и т.д.
        items.sort(key=lambda t: positions[t['id']])
    version = sha256(json.dumps([order, items, counts], ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    if offset and body.get('version') != version:
        return {'changed': True}
    if not offset and body.get('version') == version:
        return {'unchanged': True}
    result = {'tasks': items[offset:offset + PAGE_SIZE], 'total': len(items), 'version': version}
    if board:
        result['counts'] = counts
    elif not offset:
        result['order'] = order
    return result
