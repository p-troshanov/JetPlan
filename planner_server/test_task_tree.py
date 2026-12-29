"""Проверки периодов и подзадач без рабочих данных и Telegram."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from companion.web import LocalPlanner
from planner_server import projects
from planner_server.task_pages import task_page


class TaskTreeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.planners = {i: LocalPlanner(Path(folder.name) / f'{i}.sqlite3') for i in (1, 2)}
        self.app = SimpleNamespace(db=self.planners[1].domains.db, workspace=self.planners.__getitem__)
        with self.app.db.connection() as conn:
            conn.execute('CREATE TABLE project_members(owner INTEGER, project TEXT, member INTEGER)')

    def request(self, method='GET', path='/api/tasks', account=1, **body):
        return projects.request(self.app, account, method, path, body)

    def update(self, task, account=1, **body):
        return self.request('PUT', '/api/tasks/' + task['id'], account, revision=task['revision'], **body)

    def test_calendar(self):
        with self.assertRaises(ValueError):
            self.request('POST', description='A', start_date='2030-01-03', due_date='2030-01-02')
        with self.assertRaises(ValueError):
            self.request('POST', description='A', start_date='2030-02-29')
        t = self.request('POST', description='A', start_date='2030-01-01', due_date='2030-01-05',
                         recurrence_rule='FREQ=WEEKLY')
        t = self.update(t, status='completed')
        self.assertEqual((t['start_date'], t['due_date']), ('2030-01-08', '2030-01-12'))
        t = self.update(t, start_date=None)
        self.assertIsNone(t['start_date'])

    def test_kanban_pages(self):
        tasks = [dict(id=str(n), description='Задача', priority='high' if n < 60 else 'low',
                      status='pending', category_id='a' if n < 60 else None) for n in range(103)]
        for mode, counts in [('priority', {'priority:high': 60, 'priority:low': 43}),
                             ('category', {'category:a': 60, 'category:none': 43}),
                             ('date', {'date:none': 103})]:
            query = {'view': 'kanban', 'mode': mode}
            ids = []
            for offset, size in [(0, 50), (50, 50), (100, 3)]:
                page = task_page(tasks, [], dict(query, offset=offset))
                self.assertEqual(page['counts'], counts)
                self.assertEqual(len(page['tasks']), size)
                ids.extend(t['id'] for t in page['tasks'])
                query['version'] = page['version']
            self.assertEqual(len(set(ids)), 103)
            if mode != 'date':
                self.assertIn('60', ids[:2])

    def test_tree(self):
        p = self.request('POST', description='Основная')
        c = self.request('POST', description='Первая', parent_task_id=p['id'])
        with self.assertRaises(ValueError):
            self.update(p, parent_task_id=c['id'])
        with self.assertRaises(ValueError):
            self.request('POST', description='Вложенная', parent_task_id=c['id'])
        self.assertEqual(task_page(self.request(), [], {})['total'], 1)
        board = task_page(self.request(), [], {'view': 'kanban'})
        self.assertEqual({t['id'] for t in board['tasks']}, {p['id'], c['id']})
        self.assertEqual(board['total'], 2)
        search = task_page(self.request(), [], {'filters': {'searchQuery': 'первая'}})
        self.assertEqual(search['tasks'][0]['id'], c['id'])
        c = self.update(c, status='completed')
        page = task_page(self.request(), [], {})
        self.assertEqual(page['tasks'][0]['subtasks'][0]['status'], 'completed')
        self.update(c, parent_task_id=None, status='pending')
        self.assertEqual(task_page(self.request(), [], {})['total'], 2)

    def test_guest(self):
        group = self.request('POST', '/api/categories', name='Проект')['id']
        with self.app.db.connection() as conn:
            conn.execute('INSERT INTO project_members VALUES(1,?,2)', (group,))
        parent = self.request('POST', description='Parent', category_id=group)
        private = self.request('POST', description='Private')
        prefix = 'guest~1~'
        child = self.request('POST', account=2, description='Child', category_id=prefix+group,
                             parent_task_id=prefix+parent['id'])
        self.assertEqual(child['parent_task_id'], prefix+parent['id'])
        self.assertEqual(len(self.request(account=2)), 2)
        with self.assertRaises(KeyError):
            self.update(child, account=2, parent_task_id=prefix+private['id'])
        with self.assertRaises(ValueError):
            self.update(parent, category_id=None)
        self.update(child, account=2, status='completed')
        self.assertEqual(task_page(self.request(account=2), [], {})['tasks'][0]['subtasks'][0]['status'], 'completed')

    def test_move_tree(self):
        group = self.request('POST', '/api/categories', name='Проект')['id']
        p = self.request('POST', description='Основная')
        first = self.request('POST', description='Первая', parent_task_id=p['id'], status='completed')
        second = self.request('POST', description='Вторая', parent_task_id=p['id'])
        versions = {first['id']: first['revision'], second['id']: second['revision']}
        with self.assertRaisesRegex(ValueError, 'версии подзадач'):
            self.update(p, category_id=group, child_revisions={first['id']: first['revision']})
        self.assertTrue(all(not t['category_id'] for t in self.request()))
        with self.app.db.connection() as conn:
            conn.execute('INSERT INTO project_members VALUES(1,?,2)', (group,))
        with self.assertRaisesRegex(ValueError, 'общим'):
            self.update(p, category_id=group, child_revisions=versions)
        result = self.update(p, category_id=group, child_revisions=versions, share_children=True)
        self.assertEqual(len(self.request(account=2)), 3)
        self.assertTrue(all(t['category_id'] == group for t in self.request()))
        self.assertEqual(result['child_revisions'][first['id']], first['revision']+1)
        self.update(result, category_id=None, child_revisions=result['child_revisions'], detach_children=[second['id']])
        tasks = {t['id']: t for t in self.request()}
        self.assertEqual(tasks[first['id']]['parent_task_id'], p['id'])
        self.assertEqual(tasks[first['id']]['status'], 'completed')
        self.assertIsNone(tasks[first['id']]['category_id'])
        self.assertIsNone(tasks[second['id']]['parent_task_id'])
        self.assertEqual(tasks[second['id']]['category_id'], group)
