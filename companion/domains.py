"""Базовые предметные операции. Схема JSON и actions описаны в docs/memory.md."""
from __future__ import annotations
from contextlib import nullcontext

from datetime import date, datetime
import hashlib
import json
import re

from .core import Database, dumps, new_id, utc_now
from .memory import RevisionConflict


class Domains:
    # Один формат сущностей; строгие поля предотвращают тихие опечатки модели.
    FIELDS = {
        "goal": {"title", "reason", "outcome", "horizon", "status", "project_id", "next_step"},
        "wish": {"title", "reason", "horizon", "status", "goal_id"},
        "milestone": {"title", "goal_id", "due_at", "status"},
        "task": {"title", "text", "next_step", "start_date", "due_date", "due_at", "status", "goal_id", "project_id", "contact_id", "priority", "recurrence_rule", "timezone", "order_index", "completed_at", "parent_task_id"},
        "commitment": {"title", "next_step", "due_at", "status", "goal_id", "project_id", "contact_id"},
        "daily_plan": {"title", "date", "task_ids", "status"},
        "contact": {"name", "aliases", "relationship", "notes", "status"},
        "interaction": {"title", "contact_id", "text", "occurred_at", "commitment_id", "status"},
        "contact_fact": {"title", "contact_id", "text", "certainty", "status"},
        "account": {"name", "currency", "opening_balance_minor", "opening_at", "status"},
        "category": {"name", "flow", "status"},
        "transaction": {"amount_minor", "currency", "flow", "account_id", "to_account_id", "category_id", "occurred_at", "description", "status"},
        "debt": {"title", "contact_id", "direction", "amount_minor", "currency", "borrowed_date", "description", "status", "original_amount_minor", "original_currency", "exchange_rate", "rate_date", "rate_effective_date", "rate_source", "installment_minor"},
        "debt_payment": {"debt_id", "amount_minor", "currency", "payment_date", "description", "status"},
        "learning_goal": {"title", "goal_id", "outcome", "status"},
        "learning_item": {"title", "learning_goal_id", "text", "materials", "next_review_at", "status"},
        "recall_card": {"title", "learning_item_id", "question", "reference_answer", "learned_at", "next_review_at", "status"},
        "recall_window": {"title", "date", "window", "due_at", "end_at", "status"},
        "recall_attempt": {"title", "recall_card_id", "recall_window_id", "date", "question", "sent_at", "answer", "status"},
        "review": {"title", "learning_item_id", "occurred_at", "result", "errors", "next_review_at", "status"},
        "note": {"title", "text", "project_id", "contact_id", "goal_id", "status"},
        "inbox_item": {"title", "text", "status"},
        "link": {"title", "url", "note_id", "project_id", "status"},
        "project": {"title", "aliases", "description", "workspace_path", "outcome", "next_step", "status", "notification_chat_id", "notification_thread_id", "notification_topic_name"},
        "decision": {"title", "text", "reason", "project_id", "goal_id", "status"},
        "reference": {"title", "text", "url", "project_id", "status"},
    }
    REQUIRED = {
        "contact": {"name"}, "account": {"name", "currency"}, "category": {"name"},
        "transaction": {"amount_minor", "currency", "flow", "account_id", "occurred_at"},
        "debt": {"title", "contact_id", "direction", "amount_minor", "currency", "borrowed_date"},
        "debt_payment": {"debt_id", "amount_minor", "currency", "payment_date"},
        "interaction": {"title", "contact_id"}, "contact_fact": {"title", "contact_id", "text"},
        "review": {"title", "learning_item_id", "result"},
        "learning_item": {"title"},
        "recall_card": {"title", "learning_item_id", "question", "reference_answer", "learned_at", "next_review_at"},
        "recall_window": {"title", "date", "window", "due_at", "end_at"},
        "recall_attempt": {"title", "recall_card_id", "recall_window_id", "date", "question"},
    }
    LINKS = {
        "goal_id": "goal", "project_id": "project", "contact_id": "contact",
        "commitment_id": "commitment", "account_id": "account", "to_account_id": "account",
        "category_id": "category", "learning_goal_id": "learning_goal",
        "learning_item_id": "learning_item", "note_id": "note",
        "debt_id": "debt",
        "parent_task_id": "task",
        "recall_card_id": "recall_card", "recall_window_id": "recall_window",
    }
    STATUSES = {"active", "open", "pending", "in_progress", "done", "cancelled", "archived", "paused"}

    def __init__(self, db: Database):
        self.db = db
        self.initialize()

    def initialize(self):
        with self.db.connection() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS domains_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                INSERT OR IGNORE INTO domains_meta VALUES('schema_version','1');
                CREATE TABLE IF NOT EXISTS domains_entities(
                    id TEXT PRIMARY KEY,kind TEXT NOT NULL,data TEXT NOT NULL,
                    source_id TEXT NOT NULL,revision INTEGER NOT NULL,
                    created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS domains_kind ON domains_entities(kind);
                CREATE TABLE IF NOT EXISTS domains_audit(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,entity_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,action TEXT NOT NULL,source_id TEXT NOT NULL,
                    before_json TEXT,after_json TEXT NOT NULL,reason TEXT,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS domains_operations(
                    id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,result TEXT NOT NULL);
            """)
        from companion.planning import initialize
        initialize(self.db)

    @staticmethod
    def _entity(row):
        if row is None:
            return None
        result = dict(row)
        result["data"] = json.loads(result["data"])
        return result

    @staticmethod
    def _moment(value, name):
        if not isinstance(value, str):
            raise ValueError(f"{name}: нужна ISO-строка с timezone.")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError(f"{name}: неверный ISO timestamp.") from error
        if parsed.tzinfo is None:
            raise ValueError(f"{name}: нужен timezone.")

    def _validate(self, c, kind, data, previous=None, identity=None):
        unknown = set(data) - self.FIELDS[kind] - {"tags"}
        if unknown:
            raise ValueError(f"Неизвестные поля {kind}: {sorted(unknown)}")
        for name in self.REQUIRED.get(kind, {"title"}):
            if name not in data or data[name] is None or data[name] == "":
                raise ValueError(f"{kind}.{name} обязательно.")
        if not isinstance(data.get("status"), str) or data["status"] not in self.STATUSES:
            raise ValueError("Недопустимый status.")
        for name, value in data.items():
            if value is None:
                if name in self.REQUIRED.get(kind, {"title"}):
                    raise ValueError(f"Нельзя очистить обязательное поле {name}.")
                continue
            if kind == "task" and name in {"priority", "order_index"}:
                if type(value) is not int or (name == "priority" and value not in {1, 2, 3}) or (name == "order_index" and value < 0):
                    raise ValueError(f"{name}: priority 1..3, order_index >= 0, целое число.")
            elif name in {"amount_minor", "opening_balance_minor", "original_amount_minor", "installment_minor"}:
                if type(value) is not int:
                    raise ValueError(f"{name}: целое число минимальных единиц, не float/bool.")
                if name != "opening_balance_minor" and value <= 0:
                    raise ValueError("amount_minor должен быть положительным.")
            elif name in {"aliases", "tags", "task_ids", "materials", "errors"}:
                if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
                    raise ValueError(f"{name}: список непустых строк.")
            elif not isinstance(value, str):
                raise ValueError(f"{name}: строка.")
            if name.endswith("_at") and value is not None:
                self._moment(value, name)
            if name in {"currency", "original_currency"} and not re.fullmatch(r"[A-Z]{3}", value):
                raise ValueError("currency: три заглавные буквы, например RUB.")
            if name == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ValueError("date: YYYY-MM-DD.")
            if name == "date":
                date.fromisoformat(value)
            if name in self.LINKS and value:
                linked = c.execute("SELECT kind FROM domains_entities WHERE id=?", (value,)).fetchone()
                if linked is None or linked[0] != self.LINKS[name]:
                    raise ValueError(f"{name}: неизвестная сущность {value}.")
        for task_id in data.get("task_ids") or []:
            row = c.execute("SELECT kind FROM domains_entities WHERE id=?", (task_id,)).fetchone()
            if row is None or row[0] != "task":
                raise ValueError(f"Неизвестная задача {task_id}.")
        if kind == "contact_fact" and data.get("certainty", "fact") not in {"fact", "hypothesis"}:
            raise ValueError("certainty: fact/hypothesis.")
        if kind == 'recall_card':
            from datetime import timedelta
            learned = datetime.fromisoformat(data['learned_at'].replace('Z', '+00:00'))
            due = datetime.fromisoformat(data['next_review_at'].replace('Z', '+00:00'))
            if due < learned + timedelta(days=3):
                raise ValueError('Первое вспоминание — не раньше трёх суток после изучения.')
        if kind in {"task", "project"}:
            from companion.planning import validate
            validate(c, kind, data, identity)
        if kind in {'debt', 'debt_payment'}:
            from companion.debts import validate
            validate(self, c, kind, data, previous, identity)
        if kind == "category" and data.get("flow") not in {None, "expense", "income"}:
            raise ValueError("Категория: expense/income.")
        if kind == "account" and previous:
            if data["currency"] != previous["currency"]:
                raise ValueError("Валюта существующего счёта неизменяема.")
        if kind == "transaction":
            if data["flow"] not in {"income", "expense", "transfer"}:
                raise ValueError("flow: income/expense/transfer.")
            if data["status"] not in {"active", "cancelled"}:
                raise ValueError("Транзакция: active/cancelled.")
            account = self._entity(c.execute("SELECT * FROM domains_entities WHERE id=?", (data["account_id"],)).fetchone())
            if account["data"]["currency"] != data["currency"]:
                raise ValueError("Валюта операции отличается от счёта.")
            if data["flow"] == "transfer":
                target = data.get("to_account_id")
                if not target or target == data["account_id"]:
                    raise ValueError("Нужен другой to_account_id.")
                destination = self._entity(c.execute("SELECT * FROM domains_entities WHERE id=?", (target,)).fetchone())
                if destination["data"]["currency"] != data["currency"]:
                    raise ValueError("Конверсия валют не реализована; курс не придумывается.")
                if data.get("category_id"):
                    raise ValueError("Перевод не имеет расходной категории.")
            elif data.get("to_account_id"):
                raise ValueError("to_account_id допустим только для transfer.")
            if data.get("category_id"):
                category = self._entity(c.execute("SELECT * FROM domains_entities WHERE id=?", (data["category_id"],)).fetchone())
                if category["data"].get("flow") not in {None, data["flow"]}:
                    raise ValueError("Категория другого направления.")

    def apply(self, operation: dict, source_id: str, *, connection=None, fingerprint_operation=None, after_write=None) -> dict:
        """{action:'task.upsert',id?:...,data:{...},operation_id?:...,expected_revision?:...}."""
        from companion.planner_remote import settings, routed, call
        remote = settings(database=self.db.path)
        if remote and isinstance(operation, dict) and routed(operation.get('action')):
            return call(remote, '/bridge/apply', {'operation': operation, 'source_id': source_id})
        if not isinstance(operation, dict) or not isinstance(source_id, str) or not source_id.strip():
            raise ValueError("Нужны operation-объект и source_id.")
        if set(operation) - {"action", "id", "data", "operation_id", "expected_revision", "reason"}:
            raise ValueError("Неизвестные поля операции.")
        action = operation.get("action", "")
        if not isinstance(action, str):
            raise ValueError("action — строка.")
        parts = action.split(".")
        if len(parts) != 2 or parts[0] not in self.FIELDS or parts[1] not in {"upsert", "correct", "complete", "cancel", "archive"}:
            raise ValueError(f"Неизвестный action {action}")
        kind, verb = parts
        payload = dumps({"source_id": source_id, "operation": operation if fingerprint_operation is None else fingerprint_operation})
        # Стабильный slot защищает и от другого разбора того же события после сбоя.
        # Для двух однотипных записей из одного сообщения service задаёт отдельные operation_id.
        slot = dumps([source_id, action, operation.get("id")])
        op_id = operation.get("operation_id") or hashlib.sha256(slot.encode()).hexdigest()
        if not isinstance(op_id, str) or not op_id:
            raise ValueError("operation_id: непустая строка.")
        fingerprint = hashlib.sha256(payload.encode()).hexdigest()
        with (nullcontext(connection) if connection is not None else self.db.transaction()) as c:
            done = c.execute("SELECT * FROM domains_operations WHERE id=?", (op_id,)).fetchone()
            if done:
                if done["fingerprint"] != fingerprint:
                    raise ValueError("operation_id уже использован с другим содержимым.")
                return json.loads(done["result"])
            identity = operation.get("id")
            if identity is not None and (not isinstance(identity, str) or not identity.strip()):
                raise ValueError("id: непустая строка.")
            old = self._entity(c.execute("SELECT * FROM domains_entities WHERE id=?", (identity,)).fetchone()) if identity else None
            if old and old["kind"] != kind:
                raise ValueError("ID принадлежит другой области.")
            if verb != "upsert" and not old:
                raise KeyError(identity)
            actual = old["revision"] if old else 0
            expected = operation.get("expected_revision")
            if expected is not None and (type(expected) is not int or expected != actual):
                raise RevisionConflict(f"{identity}: ожидалась ревизия {expected}, сейчас {actual}")
            if old and kind in {"transaction", "account", "debt", "debt_payment"} and verb == "upsert":
                raise ValueError("Исправление финансовой записи: correct + reason + expected_revision.")
            if verb == "correct":
                if not isinstance(operation.get("reason"), str) or not operation["reason"].strip() or expected is None:
                    raise ValueError("correct требует reason и expected_revision.")
            patch = operation.get("data", {})
            if not isinstance(patch, dict):
                raise ValueError("data должен быть объектом.")
            if verb in {"complete", "cancel", "archive"} and patch:
                raise ValueError("Смена статуса не принимает data.")
            if kind in {"transaction", "debt_payment"} and verb in {"complete", "archive"}:
                raise ValueError("Финансовые операции отменяются, а не завершаются/архивируются.")
            if kind in {"transaction", "debt", "debt_payment"} and verb == "cancel" and (not operation.get("reason") or expected is None):
                raise ValueError("Отмена финансовой операции требует reason и expected_revision.")
            data = {**(old["data"] if old else {"status": "active"}), **patch}
            if kind == "task":
                from companion.planning import task_defaults
                data = task_defaults(data)
            if verb in {"complete", "cancel", "archive"}:
                data["status"] = {"complete": "done", "cancel": "cancelled", "archive": "archived"}[verb]
            self._validate(c, kind, data, old["data"] if old else None, identity)
            now = utc_now()
            identity = identity or new_id(kind + "_")
            if kind == "task":
                from companion.planning import transition
                data = transition(c, identity, old, data, verb, source_id, now)
            result = {"id": identity, "kind": kind, "data": data, "source_id": source_id,
                      "revision": actual + 1, "created_at": old["created_at"] if old else now, "updated_at": now}
            c.execute("INSERT INTO domains_entities VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data,source_id=excluded.source_id,revision=excluded.revision,updated_at=excluded.updated_at",
                      (identity, kind, dumps(data), source_id, actual + 1, result["created_at"], now))
            c.execute("INSERT INTO domains_audit(entity_id,revision,action,source_id,before_json,after_json,reason,created_at) VALUES(?,?,?,?,?,?,?,?)",
                      (identity, actual + 1, action, source_id, dumps(old) if old else None, dumps(result), operation.get("reason"), now))
            # Учебный повтор обновляет следующую дату в той же транзакции, с отдельной ревизией.
            if kind == "review" and data.get("next_review_at") and data["status"] != "cancelled":
                self._review_schedule(c, data["learning_item_id"], data["next_review_at"], source_id, now)
            if after_write is not None:
                result = after_write(c, result)
            c.execute("INSERT INTO domains_operations VALUES(?,?,?)", (op_id, fingerprint, dumps(result)))
        return result

    def _review_schedule(self, c, item_id, next_review_at, source_id, now):
        old = self._entity(c.execute("SELECT * FROM domains_entities WHERE id=?", (item_id,)).fetchone())
        updated = dict(old)
        updated["data"] = {**old["data"], "next_review_at": next_review_at}
        updated.update(revision=old["revision"] + 1, source_id=source_id, updated_at=now)
        c.execute("UPDATE domains_entities SET data=?,revision=?,source_id=?,updated_at=? WHERE id=?",
                  (dumps(updated["data"]), updated["revision"], source_id, now, item_id))
        c.execute("INSERT INTO domains_audit(entity_id,revision,action,source_id,before_json,after_json,created_at) VALUES(?,?,?,?,?,?,?)",
                  (item_id, updated["revision"], "learning_item.schedule_review", source_id, dumps(old), dumps(updated), now))

    def query(self, operation: dict, *, connection=None) -> dict:
        """Actions: KIND.get/list, audit.list, finance.summary. Никаких LLM/сети."""
        from companion.planner_remote import settings, routed, call
        remote = settings(database=self.db.path)
        if remote and isinstance(operation, dict) and routed(operation.get('action')):
            return call(remote, '/bridge/query', {'operation': operation})
        if not isinstance(operation, dict):
            raise ValueError("query — объект.")
        action = operation.get("action", "")
        if not isinstance(action, str):
            raise ValueError("action — строка.")
        if action == "finance.summary":
            return self._finance(operation)
        if action == 'debt.summary':
            from companion.debts import summary
            return summary(self, operation)
        if action.startswith('planning.'):
            from companion.planning import query
            return query(self, operation)
        if action == "audit.list":
            limit = self._limit(operation)
            with self.db.connection() as c:
                rows = c.execute("SELECT * FROM domains_audit WHERE entity_id=? ORDER BY seq DESC LIMIT ?", (operation["id"], limit)).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["before"] = json.loads(item.pop("before_json")) if item["before_json"] else None
                item["after"] = json.loads(item.pop("after_json"))
                items.append(item)
            return {"items": items}
        parts = action.split(".")
        if len(parts) != 2 or parts[0] not in self.FIELDS or parts[1] not in {"get", "list"}:
            raise ValueError(f"Неизвестный query action {action}")
        kind, verb = parts
        with (nullcontext(connection) if connection is not None else self.db.connection()) as c:
            if verb == "get":
                return {"item": self._entity(c.execute("SELECT * FROM domains_entities WHERE id=? AND kind=?", (operation["id"], kind)).fetchone())}
            # Точный фильтр по JSON, без потери integer money в SQLite JSON casting.
            rows = c.execute("SELECT * FROM domains_entities WHERE kind=? ORDER BY created_at,id", (kind,)).fetchall()
        filters = operation.get("filters", {})
        if not isinstance(filters, dict) or set(filters) - self.FIELDS[kind] - {"tags"}:
            raise ValueError("Недопустимый filters.")
        if not isinstance(operation.get("text", ""), str):
            raise ValueError("text — строка.")
        text = operation.get("text", "").casefold().replace("ё", "е")
        result = []
        for row in rows:
            value = self._entity(row)
            if any(value["data"].get(k) != v for k, v in filters.items()):
                continue
            if text and text not in dumps(value["data"]).casefold().replace("ё", "е"):
                continue
            result.append(value)
        limit = self._limit(operation)
        offset = operation.get("offset", 0)
        if type(offset) is not int or offset < 0:
            raise ValueError("offset: неотрицательное целое.")
        return {"items": result[offset:offset + limit], "total": len(result)}

    @staticmethod
    def _limit(operation):
        value = operation.get("limit", 50)
        if type(value) is not int or not 1 <= value <= 500:
            raise ValueError("limit: 1..500")
        return value

    def _finance(self, operation):
        account_id = operation.get("account_id")
        currency = operation.get("currency")
        if account_id is not None and (not isinstance(account_id, str) or not account_id):
            raise ValueError("account_id — непустая строка.")
        if currency is not None and (not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)):
            raise ValueError("currency — три заглавные буквы.")
        for name in ("after", "before"):
            if operation.get(name):
                self._moment(operation[name], name)
        with self.db.connection() as c:
            accounts = [self._entity(r) for r in c.execute("SELECT * FROM domains_entities WHERE kind='account'")]
            transactions = [self._entity(r) for r in c.execute("SELECT * FROM domains_entities WHERE kind='transaction'")]
        known = {a["id"]: a for a in accounts}
        if account_id and account_id not in known:
            raise KeyError(account_id)
        totals = {}
        balances = []
        for account in accounts:
            data = account["data"]
            if account_id and account["id"] != account_id or currency and data["currency"] != currency:
                continue
            opening = data.get("opening_balance_minor")
            balances.append({"account_id": account["id"], "currency": data["currency"],
                             "balance_minor": opening, "net_change_minor": 0,
                             "basis": "opening_plus_recorded" if opening is not None else "unknown_opening"})
        for record in transactions:
            data = record["data"]
            if data["status"] != "active" or currency and data["currency"] != currency:
                continue
            when = datetime.fromisoformat(data["occurred_at"].replace("Z", "+00:00"))
            # Движение после известного начального баланса; до opening_at уже учтено в нём.
            for balance in balances:
                aid = balance["account_id"]
                opening_at = known[aid]["data"].get("opening_at")
                if opening_at and when < datetime.fromisoformat(opening_at.replace("Z", "+00:00")):
                    continue
                delta = 0
                if data["account_id"] == aid:
                    delta = data["amount_minor"] * (1 if data["flow"] == "income" else -1)
                elif data["flow"] == "transfer" and data["to_account_id"] == aid:
                    delta = data["amount_minor"]
                balance["net_change_minor"] += delta
                if balance["balance_minor"] is not None:
                    balance["balance_minor"] += delta
            if account_id and data["account_id"] != account_id and data.get("to_account_id") != account_id:
                continue
            if operation.get("after") and when < datetime.fromisoformat(operation["after"].replace("Z", "+00:00")):
                continue
            if operation.get("before") and when > datetime.fromisoformat(operation["before"].replace("Z", "+00:00")):
                continue
            total = totals.setdefault(data["currency"], {"income_minor": 0, "expense_minor": 0, "transfer_minor": 0, "categories": {}})
            total[data["flow"] + "_minor"] += data["amount_minor"]
            if data["flow"] == "expense":
                cat = data.get("category_id") or "uncategorized"
                total["categories"][cat] = total["categories"].get(cat, 0) + data["amount_minor"]
        return {"totals": totals, "accounts": balances,
                "balance_scope": "all_recorded_since_opening; date_filters_apply_only_to_totals"}
