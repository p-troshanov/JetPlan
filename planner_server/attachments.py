"""Проверка и сохранение набора изображений одной задачи."""
from email.parser import BytesParser
from email.policy import default
import json
import secrets

MAX_FILE = 8 * 1024 * 1024
MAX_COUNT = 10


def valid_image(mime, content):
    signatures = {'image/png': (b'\x89PNG\r\n\x1a\n',),
                  'image/jpeg': (b'\xff\xd8\xff',),
                  'image/gif': (b'GIF87a', b'GIF89a')}
    return content.startswith(signatures.get(mime, ())) or (
        mime == 'image/webp' and content.startswith(b'RIFF') and content[8:12] == b'WEBP')


def read_changes(headers, stream):
    size = int(headers.get('Content-Length', 0))
    if not 0 < size <= MAX_COUNT * MAX_FILE + 65536:
        raise ValueError('Недопустимый размер вложений')
    if headers.get_content_type() != 'multipart/form-data' or not headers.get_boundary():
        raise ValueError('Ожидались файлы изображений')
    raw = stream.read(size)
    if len(raw) != size:
        raise ValueError('Не все данные получены')
    message = BytesParser(policy=default).parsebytes(
        b'Content-Type: ' + headers['Content-Type'].encode('ascii') + b'\r\n\r\n' + raw)
    if message.defects or not message.is_multipart():
        raise ValueError('Повреждён список вложений')
    saved = keep = None
    files = []
    for part in message.iter_parts():
        name = part.get_param('name', header='content-disposition')
        content = part.get_payload(decode=True)
        if not content or part.defects:
            raise ValueError('Повреждённое вложение')
        if name == 'changes':
            if len(content) > 4096 or saved is not None:
                raise ValueError('Некорректный список вложений')
            changes = json.loads(content)
            if not isinstance(changes, dict):
                raise ValueError('Некорректные изменения')
            saved, keep = changes.get('saved'), changes.get('keep')
        elif name == 'image':
            mime = part.get_content_type()
            if len(content) > MAX_FILE or not valid_image(mime, content):
                raise ValueError('Допустимы PNG, JPEG, GIF и WebP до 8 МБ')
            files.append((mime, content))
        else:
            raise ValueError('Неизвестный тип вложения')
    for ids in (saved, keep):
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
            raise ValueError('Некорректный список изображений')
    if not set(keep) <= set(saved) or len(keep) + len(files) > MAX_COUNT:
        raise ValueError('Проверь список вложений. Максимум 10 изображений.')
    return saved, keep, files


def save_changes(db, task_id, saved, keep, files):
    with db.transaction() as c:
        current = [r[0] for r in c.execute('SELECT id FROM task_images WHERE task_id=? ORDER BY rowid', (task_id,))]
        if saved != current:
            return None
        c.executemany('DELETE FROM task_images WHERE task_id=? AND id=?',
                      [(task_id, key) for key in current if key not in keep])
        for mime, data in files:
            c.execute('INSERT INTO task_images(id,task_id,mime,content) VALUES(?,?,?,?)',
                      (secrets.token_hex(16), task_id, mime, data))
        return [r[0] for r in c.execute('SELECT id FROM task_images WHERE task_id=? ORDER BY rowid', (task_id,))]
