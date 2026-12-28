"""Проверки переходов статуса без доступа к реальным чатам и данным."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from companion.web import LocalPlanner
from planner_server.app import Application
from planner_server.task_pages import task_page


class TaskStatusTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.planner = LocalPlanner(str(Path(folder.name) / 'tasks.sqlite3'))
        self.app = SimpleNamespace(db=self.planner.domains.db, notification_lock=threading.Lock(), telegram=Mock())

    def test_cancel_and_reopen(self):
        project = self.planner.request('POST', '/api/categories', {
            'name': 'Проект', 'notification_chat_id': '-12345', 'notification_thread_id': '42'})
        task = self.planner.request('POST', '/api/tasks', {
            'description': 'Проверка', 'category_id': project['id'], 'due_at': '2099-01-01T10:00:00Z',
            'reminder_enabled': True, 'recurrence_rule': 'FREQ=DAILY;INTERVAL=1'})
        Application.deliver_completions(self.app)
        self.app.telegram.reset_mock()
        path = '/api/tasks/' + task['id']
        for status in ('cancelled', 'cancelled'):
            task = self.planner.request('PUT', path, {'revision': task['revision'], 'status': status})
        self.assertEqual(task['status'], 'cancelled')
        self.assertFalse(task['reminder_enabled'])
        self.assertEqual(task['due_at'], '2099-01-01T10:00:00Z')
        self.assertEqual(task_page([task], [], {'filters': {'selectedStatus': 'completed', 'hideFutureTasks': False}})['total'], 1)
        self.assertEqual(task_page([task], [], {'filters': {'hideFutureTasks': False}})['total'], 0)
        Application.deliver_completions(self.app)
        Application.deliver_completions(self.app)
        self.app.telegram.send.assert_called_once_with('-12345', '🚫 Задача отменена\nПроект · Проверка', message_thread_id=42)
        task = self.planner.request('PUT', path, {'revision': task['revision'], 'status': 'pending'})
        self.assertEqual(task['status'], 'pending')

    def test_no_project_no_notice(self):
        task = self.planner.request('POST', '/api/tasks', {'description': 'Личная'})
        for status in ('completed', 'cancelled'):
            task = self.planner.request('PUT', '/api/tasks/' + task['id'], {'revision': task['revision'], 'status': status})
            self.assertEqual(task['status'], status)
        Application.deliver_completions(self.app)
        self.app.telegram.send.assert_not_called()
