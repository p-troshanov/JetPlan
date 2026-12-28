"""Проверки повторов на изолированной базе без отправки сообщений."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from companion.memory import RevisionConflict
from companion.web import LocalPlanner, ROLLOVER_KEY


class RecurrenceTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.planner = LocalPlanner(Path(folder.name) / 'tasks.sqlite3')

    def create(self, **fields):
        return self.planner.request('POST', '/api/tasks', {'description': 'Тест', **fields})

    def update(self, task, **fields):
        return self.planner.request('PUT', '/api/tasks/' + task['id'], {'revision': task['revision'], **fields})

    def test_rollover(self):
        recurring = self.create(due_date='2026-01-01', recurrence_rule='FREQ=DAILY')
        for mode, expected in [('undated', None), ('today', '2026-03-10')]:
            ordinary = self.create(due_date='2026-01-02')
            self.planner.domains.db.set_state(ROLLOVER_KEY, {'mode': mode, 'last_day': '2026-03-09'})
            self.assertEqual(self.planner.roll_overdue_tasks(now=datetime.fromisoformat('2026-03-10T12:00+04:00')), 1)
            self.assertEqual(self.planner.get('task', recurring['id'])['revision'], recurring['revision'])
            self.assertEqual(self.planner.get('task', ordinary['id'])['data']['due_date'], expected)

    @patch('companion.domains.utc_now', return_value='2026-03-11T08:00:00+00:00')
    def test_intervals(self, _):
        for due, rule, expected in [
            ('2026-03-06', 'DAILY', '2026-03-12'),
            ('2026-03-01', 'DAILY;INTERVAL=3', '2026-03-13'),
            ('2026-03-02', 'WEEKLY;BYDAY=MO', '2026-03-16'),
            ('2026-02-23', 'WEEKLY;INTERVAL=2;BYDAY=MO,FR', '2026-03-13'),
            ('2026-01-31', 'MONTHLY', '2026-03-31'),
            ('2024-02-29', 'YEARLY', '2027-02-28'),
            ('2026-03-16', 'WEEKLY', '2026-03-23'),
        ]:
            with self.subTest(rule=rule):
                t = self.create(due_date=due, recurrence_rule='FREQ=' + rule)
                updated = self.update(t, status='completed')
                self.assertEqual(updated['due_date'], expected)
                self.assertEqual(updated['status'], 'pending')
        with self.planner.domains.db.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM planning_completions').fetchone()[0], 7)

    @patch('companion.domains.utc_now', return_value='2026-03-11T08:00:00+00:00')
    def test_time_today(self, _):
        for hour, expected in [(13, 11), (12, 12), (11, 12)]:
            t = self.create(due_at=f'2026-03-01T{hour}:00:00+04:00', start_date='2026-02-27',
                            recurrence_rule='FREQ=DAILY')
            updated = self.update(t, status='completed')
            self.assertEqual(updated['due_at'], f'2026-03-{expected}T{hour}:00:00+04:00')
            self.assertEqual(updated['start_date'], f'2026-03-{expected-2:02d}')

    def test_skip(self):
        project = self.planner.request('POST', '/api/categories', {'name': 'Тест', 'notification_chat_id': '-12345'})
        task = self.create(category_id=project['id'], due_at='2026-03-02T10:00:00+04:00',
                           recurrence_rule='FREQ=WEEKLY;BYDAY=MO', reminder_enabled=True, reminder_minutes=15)
        with patch('companion.web.datetime') as clock:
            clock.now.return_value = datetime.fromisoformat('2026-03-18T12:00:00+04:00')
            clock.fromisoformat.side_effect = datetime.fromisoformat
            updated = self.update(task, skip_occurrence=True)
        self.assertEqual(updated['due_at'], '2026-03-23T10:00:00+04:00')
        self.assertEqual(updated['reminder_minutes'], 15)
        self.assertEqual(updated['status'], 'pending')
        with self.assertRaises(RevisionConflict):
            self.update(task, skip_occurrence=True)
        with self.assertRaises(ValueError):
            self.update(self.create(), skip_occurrence=True)
        with self.planner.domains.db.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM planning_completions').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT count(*) FROM planning_notifications').fetchone()[0], 1)
