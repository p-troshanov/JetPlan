"""Проверка вложений без подключения к рабочему хранилищу."""
import io
import json
import tempfile
import threading
import unittest
from email.message import Message
from types import SimpleNamespace
from unittest.mock import Mock

from companion.web import LocalPlanner
from planner_server.app import ServerHandler


class AttachmentTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.planner = LocalPlanner(folder.name + '/test.sqlite3')
        self.task = self.planner.request('POST', '/api/tasks', {'description': 'Фото'})['id']
        with self.planner.domains.db.connection() as c:
            c.execute('CREATE TABLE task_images(id TEXT PRIMARY KEY, task_id TEXT, mime TEXT, content BLOB)')
        h = self.handler = object.__new__(ServerHandler)
        h.app = SimpleNamespace(config={'url': 'https://example.test'}, session=lambda _: 1,
                                workspace=lambda _: self.planner, project_lock=threading.Lock())
        h.headers = Message()
        h.headers['Host'] = 'example.test'
        h.headers['Origin'] = 'https://example.test'
        h.headers['Content-Type'] = 'multipart/form-data; boundary=example'
        h.json = Mock(side_effect=lambda code, result: (code, result))
        h.command = 'PUT'

    def send(self, saved, keep, files):
        parts = [b'Content-Disposition: form-data; name="changes"\r\n\r\n' +
                 json.dumps(dict(saved=saved, keep=keep)).encode()]
        for file in files:
            parts.append(b'Content-Disposition: form-data; name="image"; filename="file"\r\nContent-Type: image/png\r\n\r\n' + file)
        body = b'--example\r\n' + b'\r\n--example\r\n'.join(parts) + b'\r\n--example--\r\n'
        del self.handler.headers['Content-Length']
        self.handler.headers['Content-Length'] = str(len(body))
        self.handler.rfile = io.BytesIO(body)
        return self.handler.images(self.task, None)

    def test_batch_and_conflict(self):
        png = b'\x89PNG\r\n\x1a\n\x00\xff'
        code, ids = self.send([], [], [png, png])
        self.assertEqual((code, len(ids)), (200, 2))
        self.assertEqual(self.send([], [], [png])[0], 409)
        self.assertEqual(self.send(ids, [], [b'bad'])[0], 400)
        self.assertEqual(self.send(ids, ids, [png] * 9)[0], 400)
        self.assertEqual(self.send(ids, ids[1:], []), (200, ids[1:]))
        self.assertEqual(self.send(ids[1:], [], []), (200, []))

    def test_auth(self):
        self.handler.app.session = lambda _: None
        self.assertEqual(self.send([], [], [b'invalid'])[0], 401)
