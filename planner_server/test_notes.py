import tempfile
import unittest
from pathlib import Path

from companion.memory import RevisionConflict
from companion.web import LocalPlanner
from planner_server.notes import request


class NotesTest(unittest.TestCase):
    def test_private_notes(self):
        with tempfile.TemporaryDirectory() as folder:
            a, b = [LocalPlanner(Path(folder) / name) for name in ('a', 'b')]
            path = '/api/notes'
            data = dict(html='<p>⭐ <strong>Идея</strong></p>', source='https://t.me/example/1', tags=['идеи'])
            note = request(a, 'POST', path, data)
            self.assertEqual(request(a, 'GET', path, {}), [note])
            self.assertEqual(request(b, 'GET', path, {}), [])
            url = path + '/' + note['id']
            with self.assertRaises(RevisionConflict):
                request(b, 'PUT', url, note)
            saved = request(a, 'PUT', url, dict(note, favorite=True))
            self.assertTrue(saved['favorite'])
            with self.assertRaises(RevisionConflict):
                request(a, 'DELETE', url, note)
            request(a, 'DELETE', url, saved)
            self.assertEqual(request(a, 'GET', path, {}), [])
            for source in ['javascript:alert(1)', 'https://', 'https://a b']:
                with self.assertRaises(ValueError):
                    request(a, 'POST', path, dict(data, source=source))
