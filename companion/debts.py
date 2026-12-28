"""Проверка долгов и погашений; суммы только в целых минимальных единицах."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def validate(domains, c, kind, data, previous, identity):
    if kind not in {'debt', 'debt_payment'}:
        return
    for name in ('borrowed_date', 'payment_date', 'rate_date', 'rate_effective_date'):
        if data.get(name):
            date.fromisoformat(data[name])
    if kind == 'debt':
        if data['direction'] not in {'owe', 'owed_to_me'}:
            raise ValueError('Направление долга: owe/owed_to_me.')
        if previous and (data['currency'] != previous['currency'] or data['direction'] != previous['direction']):
            raise ValueError('Валюта и направление существующего долга неизменяемы.')
        if data.get('original_amount_minor') is not None:
            if not all(data.get(k) for k in ('original_currency', 'exchange_rate', 'rate_date', 'rate_source')):
                raise ValueError('Для конвертации нужны исходная валюта, курс, дата и источник.')
            try:
                rate = Decimal(data['exchange_rate'])
                if not rate.is_finite() or rate <= 0:
                    raise ValueError('Нужен положительный конечный курс.')
                converted = int((Decimal(data['original_amount_minor']) * rate).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
            except (InvalidOperation, OverflowError):
                raise ValueError('Некорректный курс.') from None
            if converted != data['amount_minor']:
                raise ValueError('Основная сумма не совпадает с пересчётом исходной суммы по курсу.')
        paid = sum(row['amount_minor'] for row in payments(domains, c, identity)) if identity else 0
        if data['amount_minor'] < paid:
            raise ValueError('Основная сумма меньше уже внесённых платежей.')
        if data['status'] == 'done' and data['amount_minor'] != paid:
            raise ValueError('Нельзя завершить непогашенный долг.')
    else:
        if data['status'] not in {'active', 'cancelled'}:
            raise ValueError('Погашение: active/cancelled.')
        if previous and data['debt_id'] != previous['debt_id']:
            raise ValueError('Погашение нельзя перенести на другой долг; отмените и создайте новую запись.')
        parent = domains._entity(c.execute('SELECT * FROM domains_entities WHERE id=?', (data['debt_id'],)).fetchone())['data']
        if data['currency'] != parent['currency']:
            raise ValueError('Валюта погашения отличается от валюты долга.')
        if data['payment_date'] < parent['borrowed_date']:
            raise ValueError('Платёж не может быть раньше возникновения долга.')
        if data['status'] == 'active':
            if parent['status'] in {'cancelled', 'archived'}:
                raise ValueError('Долг отменён или архивирован.')
            paid = sum(row['amount_minor'] for row in payments(domains, c, data['debt_id'], exclude=identity))
            if paid + data['amount_minor'] > parent['amount_minor']:
                raise ValueError('Платежи превышают сумму долга; уточните переплату отдельно.')


def payments(domains, c, debt_id, exclude=None):
    rows = c.execute("SELECT * FROM domains_entities WHERE kind='debt_payment'").fetchall()
    return [entry['data'] for row in rows if (entry := domains._entity(row))['id'] != exclude
            and entry['data']['debt_id'] == debt_id and entry['data']['status'] == 'active']


def schedule(remaining_minor, installment_minor, next_date):
    if type(installment_minor) is not int or installment_minor <= 0:
        raise ValueError('Нужен положительный целый размер платежа.')
    at = date.fromisoformat(next_date)
    if at.weekday() != 0:
        raise ValueError('Следующая дата должна быть понедельником.')
    if (remaining_minor + installment_minor - 1) // installment_minor > 520:
        raise ValueError('График длиннее 520 недель; уточните горизонт.')
    result = []
    while remaining_minor > 0:
        amount = min(installment_minor, remaining_minor)
        result.append({'date': at.isoformat(), 'amount_minor': amount})
        remaining_minor -= amount
        at += timedelta(days=7)
    return result


def summary(domains, operation):
    with domains.db.connection() as c:
        rows = c.execute("SELECT * FROM domains_entities WHERE kind='debt' ORDER BY created_at,id").fetchall()
        items = []
        for row in rows:
            entry = domains._entity(row)
            if operation.get('id') and entry['id'] != operation['id']:
                continue
            if entry['data']['status'] in {'cancelled', 'archived'}:
                continue
            paid = sum(p['amount_minor'] for p in payments(domains, c, entry['id']))
            item = {**entry, 'paid_minor': paid, 'remaining_minor': entry['data']['amount_minor'] - paid}
            if operation.get('next_payment_date') and entry['data'].get('installment_minor'):
                item['schedule'] = schedule(item['remaining_minor'], entry['data']['installment_minor'], operation['next_payment_date'])
            items.append(item)
    return {'items': items, 'total': len(items)}
