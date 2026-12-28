# planner_server/projects.py
# Доступ к задачам в базе владельца проекта.
from urllib.parse import unquote, quote


def grants(app, account):
    with app.db.connection() as c:
        return list(c.execute('SELECT owner,project,member FROM project_members WHERE owner=? OR member=?', (account, account)))


def split_id(value):
    if isinstance(value, str) and value.startswith('guest~'):
        _, owner, identity = value.split('~', 2)
        return int(owner), identity
    return None, value


def authorize(app, account, owner, project):
    if owner == account or (owner, project, account) not in map(tuple, grants(app, account)):
        raise KeyError(project)
    planner = app.workspace(owner)
    if planner.get('project', project)['data']['status'] in ('archived', 'cancelled'):
        raise KeyError(project)
    return planner


def resolve_task(app, account, identity):
    owner, raw = split_id(identity)
    if owner is None:
        return app.workspace(account), raw
    if not any(o == owner and m == account for o, p, m in grants(app, account)):
        raise KeyError(identity)
    planner = app.workspace(owner)
    project = planner.get('task', raw)['data'].get('project_id')
    return authorize(app, account, owner, project), raw


def decorate(item, owner):
    prefix = f'guest~{owner}~'
    item['id'] = prefix + item['id']
    item['guest'] = item['shared'] = True
    if item.get('parent_task_id'):
        item['parent_task_id'] = prefix + item['parent_task_id']
    if 'category_id' in item:
        item['category_id'] = prefix + item['category_id']
        if item.get('category'):
            decorate(item['category'], owner)
    for key in list(item):
        if key.startswith('notification_'):
            del item[key]
    return item


def request(app, account, method, path, body):
    local = app.workspace(account)
    rows = grants(app, account)
    own, incoming = {}, {}
    for owner, project, member in rows:
        if owner == account:
            own.setdefault(project, []).append(str(member))
        else:
            incoming.setdefault(owner, set()).add(project)
    if path == '/api/tasks/manual-order' and method == 'PUT' and incoming:
        ids = body.get('task_ids')
        if not isinstance(ids, list) or not all(isinstance(i,str) for i in ids) or len(set(ids)) != len(ids):
            raise ValueError('Некорректный порядок задач')
        if not set(ids) <= {t['id'] for t in request(app, account, 'GET', '/api/tasks', {})}:
            raise ValueError('Обнови список задач')
        local.domains.db.set_state('web_task_manual_order', ids)
        return {'task_ids': ids}
    categories = path.startswith('/api/categories')
    identity = unquote(path.split('/')[3]) if path.count('/') == 3 else ''
    owner, raw = split_id(identity)
    target, project = split_id(body.get('category_id'))
    if owner is not None or target is not None:
        if categories or not path.startswith('/api/tasks') or method not in ('POST','PUT','DELETE'):
            raise KeyError(path)
        if owner is not None:
            planner, raw = resolve_task(app, account, identity)
            if '/' in raw or raw in ('manual-order','reorder','') or method == 'POST':
                raise KeyError(raw)
            existing = planner.get('task', raw)
            current = existing['data']
            if body.get("revision") != existing["revision"]:
                raise ValueError("Задача изменилась. Обнови список.")
            if current['status'] == 'archived' or ('category_id' in body and (target != owner or project != current['project_id'])):
                raise ValueError('Участник не может переносить задачу между проектами')
            path = '/api/tasks/' + quote(raw, safe='')
        else:
            if method != 'POST' or path != '/api/tasks':
                raise ValueError('Создай задачу непосредственно в общем проекте')
            owner = target
            planner = authorize(app, account, owner, project)
        if 'category_id' in body:
            body = dict(body, category_id=project)
        if body.get('parent_task_id'):
            parent_owner, parent = split_id(body['parent_task_id'])
            if parent_owner != owner:
                raise ValueError('Выбери задачу из того же проекта.')
            resolve_task(app, account, body['parent_task_id'])
            body = dict(body, parent_task_id=parent)
        result = planner.request(method, path, body)
        return decorate(result, owner) if method != 'DELETE' else result
    members = body.get('members') if categories and method in ('PUT','POST') else None
    if members is not None:
        known = {m['id'] for m in app.team.members()} - {str(account)}
        if not isinstance(members,list) or any(not isinstance(m,str) or m not in known for m in members):
            raise ValueError('Проверь участников проекта')
    if (method == 'PUT' and path.startswith('/api/tasks/') and body.get('child_revisions')
            and own.get(project) and body.get('share_children') is not True):
        raise ValueError('Проект стал общим. Обнови страницу перед переносом подзадач.')
    result = local.request(method, path, body)
    if categories and (members is not None or method == 'DELETE'):
        pid = identity if method == 'DELETE' else result['id']
        with app.db.connection() as c:
            c.execute('DELETE FROM project_members WHERE owner=? AND project=?', (account,pid))
            c.executemany('INSERT INTO project_members VALUES(?,?,?)', [(account,pid,int(m)) for m in set(members or [])])
        own[pid] = members or []
    for item in result if isinstance(result,list) else [result]:
        if isinstance(item,dict) and 'id' in item:
            if categories:
                item['members'] = own.get(item['id'], [])
            item['shared'] = bool(own.get(item['id'] if categories else item.get('category_id')))
    if method == 'GET' and path in ('/api/tasks','/api/categories'):
        for source, allowed in incoming.items():
            remote = app.workspace(source)
            active = {p['id'] for p in remote.request('GET','/api/categories',{})} & allowed
            for item in remote.request('GET',path,{}):
                if (item['id'] if categories else item.get('category_id')) in active:
                    result.append(decorate(item, source))
    if method == 'GET' and path == '/api/tasks':
        visible = {task['id']: task for task in result}
        for task in result:
            parent = visible.get(task.get('parent_task_id'))
            if not parent or parent.get('category_id') != task.get('category_id'):
                task['parent_task_id'] = None
    return result
