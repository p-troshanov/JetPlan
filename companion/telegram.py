"""Минимальный Telegram Bot API, без внешних библиотек и утечек URL с токеном."""
from __future__ import annotations
import json
import socket
import os
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class TelegramError(RuntimeError):
    def __init__(self, message, code=0, retry_after=0):
        super().__init__(message)
        self.code, self.retry_after = code, retry_after


class Telegram:
    def __init__(self, token, opener=None):
        if not token or ':' not in token:
            raise ValueError('Не задан токен личного Telegram-бота.')
        self._token = token
        self._opener = opener or urlopen

    def call(self, method, payload=None, timeout=35):
        request = Request('https://api.telegram.org/bot' + self._token + '/' + method,
                          data=json.dumps(payload or {}, ensure_ascii=False).encode('utf-8'),
                          headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with self._opener(request, timeout=timeout) as response:
                result = json.loads(response.read())
        except HTTPError as error:
            try:
                result = json.loads(error.read())
            except (ValueError, OSError):
                raise TelegramError('Telegram вернул HTTP ' + str(error.code), error.code) from None
        except (URLError, TimeoutError, socket.timeout, OSError):
            raise TelegramError('Нет соединения с Telegram; очередь сохранена.') from None
        except ValueError:
            raise TelegramError('Некорректный ответ Telegram.') from None
        if not result.get('ok'):
            description = str(result.get('description', 'Ошибка Telegram')).replace(self._token, '[token]')
            raise TelegramError(description, result.get('error_code', 0), result.get('parameters', {}).get('retry_after', 0))
        return result.get('result')

    def identity(self):
        return self.call('getMe')

    def set_commands(self, owner_id):
        if not owner_id:
            return None
        commands = [('new', 'Новый постоянный чат'), ('chats', 'Выбрать прежний чат'),
                    ('main', 'Вернуться в основной чат'), ('queue', 'Фоновые дела и вопросы'),
                    ('status', 'Состояние напарника'), ('help', 'Команды и подсказки')]
        return self.call('setMyCommands', {
            'scope': {'type': 'chat', 'chat_id': int(owner_id)},
            'commands': [{'command': name, 'description': description} for name, description in commands]})

    def download(self, file_id, destination, max_bytes=20 * 1024 * 1024):
        """getFile и ограниченная потоковая загрузка; URL с секретом не выходит наружу."""
        info = self.call('getFile', {'file_id': file_id})
        remote = info.get('file_path', '')
        if (not remote or remote.startswith('/') or '..' in PurePosixPath(remote).parts
                or ':' in remote or '\\' in remote or '?' in remote or '#' in remote):
            raise TelegramError('Telegram вернул некорректный путь файла.')
        if info.get('file_size', 0) > max_bytes:
            raise ValueError('Файл больше допустимых 20 МБ.')
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + '.part')
        total = 0
        try:
            with self._opener(Request('https://api.telegram.org/file/bot' + self._token + '/' + remote), timeout=60) as response:
                with temporary.open('wb') as output:
                    while chunk := response.read(65536):
                        total += len(chunk)
                        if total > max_bytes:
                            raise ValueError('Файл больше допустимых 20 МБ.')
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
            if not total or (info.get('file_size') and total != info['file_size']):
                raise TelegramError('Telegram передал неполный файл; загрузка будет повторена.')
            temporary.replace(target)
        except (URLError, TimeoutError, OSError):
            raise TelegramError('Не удалось загрузить вложение Telegram; сообщение сохранено.') from None
        finally:
            temporary.unlink(missing_ok=True)
        return str(target)

    def updates(self, offset=0, timeout=20):
        if self._opener is urlopen:
            from companion.planner_remote import settings, call, sync_projection
            remote = settings(token=self._token)
            if remote:
                try:
                    sync_projection(remote)
                    return call(remote, '/bridge/updates', {'offset': offset, 'timeout': timeout}, timeout=timeout + 15)
                except RuntimeError:
                    raise TelegramError('Нет соединения с сервером Айзека; очередь сохранена.') from None
        return self.call('getUpdates', {'offset': offset, 'timeout': timeout,
                                     'allowed_updates': ['message', 'callback_query']}, timeout=timeout + 10)

    def send(self, chat_id, text, reply_markup=None, *, message_thread_id=None):
        # Длинный результат разбивается; markup только на последней части.
        text = str(text).strip() or 'Готово.'
        chunks = [text[i:i + 3500] for i in range(0, len(text), 3500)]
        results = []
        for index, chunk in enumerate(chunks):
            payload = {'chat_id': int(chat_id), 'text': chunk, 'disable_notification': False}
            if message_thread_id is not None:
                payload['message_thread_id'] = int(message_thread_id)
            if reply_markup and index == len(chunks) - 1:
                payload['reply_markup'] = reply_markup
            results.append(self.call('sendMessage', payload))
        return results

    def answer_callback(self, callback_id, text=''):
        return self.call('answerCallbackQuery', {'callback_query_id': callback_id, 'text': text})


def bot_mentioned(message, username):
    """Проверка Telegram entities с UTF-16 offsets, включая подписи фото."""
    if not username:
        return False
    text = message.get('text', message.get('caption', ''))
    if not isinstance(text, str):
        return False
    encoded = text.encode('utf-16-le')
    for entity in message.get('entities', message.get('caption_entities', [])):
        if entity.get('type') != 'mention':
            continue
        start, length = entity.get('offset', 0), entity.get('length', 0)
        value = encoded[start * 2:(start + length) * 2].decode('utf-16-le', errors='replace')
        if value.casefold() == '@' + username.lstrip('@').casefold():
            return True
    return False


def owner_update(update, owner_id, bot_username=''):
    """Личка владельца либо его сообщение с тегом бота в группе."""
    if not owner_id:
        return None
    callback = update.get('callback_query')
    message = callback.get('message', {}) if callback else update.get('message', {})
    sender = callback.get('from', {}) if callback else message.get('from', {})
    chat = message.get('chat', {})
    if sender.get('is_bot') or message.get('sender_chat'):
        return None
    private = chat.get('type') == 'private' and chat.get('id') == sender.get('id')
    group = chat.get('type') in {'group', 'supergroup'}
    addressed = private or (group and not callback and bot_mentioned(message, bot_username))
    if not addressed:
        return None
    if sender.get('id') != int(owner_id):
        return {'external_id': str(update['update_id']), 'chat_id': chat['id'],
                'message_thread_id': message.get('message_thread_id'),
                'denied': True, 'callback_id': callback.get('id') if callback else None}
    if callback:
        return {'external_id': str(update['update_id']), 'text': '', 'chat_id': chat['id'],
                'callback_id': callback['id'], 'callback_data': callback.get('data', '')}
    attachments = []
    if message.get('photo'):
        attachments = [dict(max(message['photo'], key=lambda p: p.get('width', 0) * p.get('height', 0)), kind='photo')]
    elif message.get('voice'):
        attachments = [dict(message['voice'], kind='voice')]
    elif message.get('document'):
        attachments = [dict(message['document'], kind='document')]
    text = message.get('text', message.get('caption', ''))
    if not isinstance(text, str):
        text = ''
    item = {'external_id': str(update['update_id']), 'text': text, 'chat_id': chat['id'],
            'message_thread_id': message.get('message_thread_id'),
            'chat_type': chat.get('type'),
            'chat_title': chat.get('title'),
            'message_id': message.get('message_id'),
            'sent_at': message.get('date'),
            'reply_to_message_id': message.get('reply_to_message', {}).get('message_id')}
    if attachments:
        item['attachments'] = attachments
    elif not text:
        item['media_error'] = 'Этот тип вложения пока не поддерживается. Пришли голосовое или фотографию через меню «Фото», либо напиши текстом.'
    return item
