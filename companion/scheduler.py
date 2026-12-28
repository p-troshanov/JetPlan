"""Устойчивый локальный планировщик. tick не вызывает сеть или модель."""
from __future__ import annotations

from contextlib import nullcontext

from calendar import monthrange
from datetime import datetime, timedelta, timezone
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from companion.core import dumps, new_id

UTC = timezone.utc


def _dt(value=None):
    if value is None:
        return datetime.now(UTC)
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(result, datetime) or result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Требуется datetime/ISO 8601 с часовым поясом")
    return result.astimezone(UTC)


def _iso(value):
    return _dt(value).isoformat(timespec="microseconds")


def _zone(name):
    if name != "Europe/Samara":
        raise ValueError("Поддерживается часовой пояс Europe/Samara")
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        # В современной Самаре UTC+4 без сезонного перевода. Работает на Windows
        # без pip/tzdata; исторические расписания этим API не поддерживаются.
        return timezone(timedelta(hours=4), name)


def _clock(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{2}:\d{2}", value):
        raise ValueError("Время должно иметь формат HH:MM")
    hour, minute = map(int, value.split(":"))
    if hour > 23 or minute > 59:
        raise ValueError("Некорректное время")
    return hour, minute


def _monthly_slot(anchor, year, month, offset=0):
    year, month = divmod(year * 12 + month - 1 + offset, 12)
    month += 1
    return anchor.replace(year=year, month=month,
                          day=min(anchor.day, monthrange(year, month)[1]))


class StaleRun(ValueError):
    """Версия, lease или состояние уже изменились. Действие не применено."""


class Scheduler:
    def __init__(self, db):
        self.db = db
        self.initialize()

    def initialize(self):
        with self.db.connection() as con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS scheduler_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                INSERT OR IGNORE INTO scheduler_meta VALUES('schema_version','1');
                CREATE TABLE IF NOT EXISTS scheduler_scenarios(
                    id TEXT PRIMARY KEY, version INTEGER NOT NULL, status TEXT NOT NULL,
                    spec TEXT NOT NULL, next_due_at TEXT NOT NULL, snoozed_until TEXT,
                    deadline_at TEXT, last_run TEXT, active_run_id TEXT);
                CREATE TABLE IF NOT EXISTS scheduler_runs(
                    id TEXT PRIMARY KEY, scenario_id TEXT NOT NULL REFERENCES scheduler_scenarios(id),
                    version INTEGER NOT NULL, due_at TEXT NOT NULL, status TEXT NOT NULL,
                    lease_token TEXT, lease_until TEXT, available_at TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, completed_at TEXT, result TEXT);
                CREATE INDEX IF NOT EXISTS scheduler_runs_scenario ON scheduler_runs(scenario_id);
            """)

    def schedule(self, scenario_id=None, *, kind="once", due_at=None, time=None,
                 interval_seconds=None, timezone="Europe/Samara", late_policy="run_latest",
                 late_grace_seconds=60, reschedule_seconds=300, quiet_hours=None,
                 cooldown_seconds=0, deadline_at=None, source_id=None, thread_id=None,
                 payload=None, now=None, connection=None):
        """Создать сценарий; повтор scenario_id с теми же параметрами идемпотентен."""
        current = _dt(now)
        zone = _zone(timezone)
        if kind not in {"once", "daily", "interval", "monthly"}:
            raise ValueError("Неизвестный kind")
        if late_policy not in {"skip", "run_latest", "reschedule"}:
            raise ValueError("Неизвестный late_policy")
        for value in (late_grace_seconds, cooldown_seconds):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ValueError("Интервалы должны быть неотрицательными числами")
        if not isinstance(reschedule_seconds, (int, float)) or reschedule_seconds <= 0:
            raise ValueError("reschedule_seconds должен быть положительным")
        if kind == "interval" and (isinstance(interval_seconds, bool) or
                                    not isinstance(interval_seconds, (int, float)) or interval_seconds <= 0):
            raise ValueError("interval_seconds должен быть положительным")
        if kind == "daily":
            if time is None:
                raise ValueError("Для daily нужно выбранное время HH:MM")
            hour, minute = _clock(time)
        if quiet_hours is not None:
            if len(quiet_hours) != 2:
                raise ValueError("quiet_hours: [начало, конец]")
            _clock(quiet_hours[0]); _clock(quiet_hours[1])
            if quiet_hours[0] == quiet_hours[1]:
                raise ValueError("Начало и конец тихих часов должны различаться")
            quiet_hours = list(quiet_hours)
        if due_at is None:
            if kind != "daily":
                raise ValueError("Нужно явно выбранное due_at")
            local = current.astimezone(zone)
            due = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if due < local:
                due += timedelta(days=1)
        else:
            due = _dt(due_at)
            if kind == "daily" and (due.astimezone(zone).hour, due.astimezone(zone).minute,
                                    due.second, due.microsecond) != (hour, minute, 0, 0):
                raise ValueError("due_at должен соответствовать времени daily")
        if due.year < 2015:
            raise ValueError("Поддерживаются современные расписания с 2015 года")
        spec = dict(kind=kind, time=time, interval_seconds=interval_seconds, timezone=timezone,
                    late_policy=late_policy, late_grace_seconds=late_grace_seconds,
                    reschedule_seconds=reschedule_seconds, quiet_hours=quiet_hours,
                    cooldown_seconds=cooldown_seconds, source_id=source_id, thread_id=thread_id,
                    payload=payload or {}, initial_due_at=_iso(due))
        scenario_id = scenario_id or new_id()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", scenario_id):
            raise ValueError("scenario_id: 1–32 латинских символа/цифры/_/-")
        deadline = _iso(deadline_at) if deadline_at is not None else None
        with (nullcontext(connection) if connection is not None else self.db.transaction()) as con:
            row = con.execute("SELECT * FROM scheduler_scenarios WHERE id=?", (scenario_id,)).fetchone()
            if row:
                if row["spec"] != dumps(spec) or row["deadline_at"] != deadline:
                    raise ValueError("scenario_id уже существует с другими параметрами")
            else:
                con.execute("INSERT INTO scheduler_scenarios VALUES(?,1,'scheduled',?,?,NULL,?,NULL,NULL)",
                            (scenario_id, dumps(spec), _iso(due), deadline))
            return self._scenario(con, scenario_id)

    def _scenario(self, con, scenario_id):
        row = con.execute("SELECT * FROM scheduler_scenarios WHERE id=?", (scenario_id,)).fetchone()
        if not row:
            raise KeyError(scenario_id)
        result = dict(row)
        result["spec"] = json.loads(result["spec"])
        return result

    def get(self, scenario_id):
        with self.db.connection() as con:
            return self._scenario(con, scenario_id)

    def list(self, *, connection=None):
        with (nullcontext(connection) if connection is not None else self.db.connection()) as con:
            return [self._scenario(con, row[0]) for row in con.execute("SELECT id FROM scheduler_scenarios ORDER BY id")]

    def _next(self, spec, due, after):
        if spec["kind"] == "once":
            return None
        if spec["kind"] == "interval":
            step = timedelta(seconds=spec["interval_seconds"])
            return due + step * max(1, (after - due) // step + 1)
        zone = _zone(spec["timezone"])
        if spec["kind"] == "monthly":
            anchor = _dt(spec["initial_due_at"]).astimezone(zone)
            local = max(due, after).astimezone(zone)
            candidate = _monthly_slot(anchor, local.year, local.month)
            if candidate <= local:
                candidate = _monthly_slot(anchor, local.year, local.month, 1)
            return candidate.astimezone(UTC)
        hour, minute = _clock(spec["time"])
        local = after.astimezone(zone)
        candidate = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= local:
            candidate += timedelta(days=1)
        return candidate.astimezone(UTC)

    def _quiet_end(self, spec, now):
        quiet = spec["quiet_hours"]
        if not quiet:
            return None
        local = now.astimezone(_zone(spec["timezone"]))
        clock = local.strftime("%H:%M")
        start, end = quiet
        inside = start <= clock < end if start < end else clock >= start or clock < end
        if not inside:
            return None
        hour, minute = _clock(end)
        result = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if result <= local:
            result += timedelta(days=1)
        return result.astimezone(UTC)

    def _run(self, con, run_id):
        row = con.execute("SELECT * FROM scheduler_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise KeyError(run_id)
        result = dict(row)
        result["scenario"] = self._scenario(con, row["scenario_id"])
        result["outbox_key"] = "scheduler:" + run_id
        result["callback_prefix"] = f"s:{row['scenario_id']}:{row['version']}:"
        result["result"] = json.loads(result["result"]) if result["result"] else None
        return result

    def get_run(self, run_id):
        with self.db.connection() as con:
            return self._run(con, run_id)

    def tick(self, now=None, *, lease_seconds=300, limit=20):
        """Атомарно захватить due runs. Истёкший lease возвращает тот же run_id."""
        current = _dt(now)
        if lease_seconds <= 0 or limit < 1:
            raise ValueError("lease_seconds и limit должны быть положительными")
        result = []
        with self.db.transaction() as con:
            con.execute("INSERT INTO scheduler_meta VALUES('last_tick',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_iso(current),))
            rows = con.execute("SELECT id FROM scheduler_scenarios WHERE status IN ('scheduled','snoozed','running') ORDER BY COALESCE(snoozed_until,next_due_at),id").fetchall()
            for row in rows:
                if len(result) >= limit:
                    break
                scenario = self._scenario(con, row[0])
                spec = scenario["spec"]
                active = None
                if scenario["active_run_id"]:
                    active = con.execute("SELECT * FROM scheduler_runs WHERE id=?", (scenario["active_run_id"],)).fetchone()
                    if active["status"] == "running" and _dt(active["lease_until"]) > current:
                        continue
                    if _dt(active["available_at"]) > current:
                        continue
                due = _dt(scenario["snoozed_until"] or scenario["next_due_at"])
                if due > current:
                    continue
                # Тихие часы/cooldown откладывают уведомление, а не deadline.
                eligible = self._quiet_end(spec, current)
                if scenario["last_run"]:
                    cooldown = _dt(scenario["last_run"]) + timedelta(seconds=spec["cooldown_seconds"])
                    if cooldown > current:
                        eligible = max(eligible or cooldown, cooldown)
                if eligible:
                    con.execute("UPDATE scheduler_scenarios SET snoozed_until=? WHERE id=?", (_iso(eligible), scenario["id"]))
                    continue
                # Явный snooze/retry и восстановление уже начатого run не являются offline-пропуском.
                late = not active and not scenario["snoozed_until"] and (current - due).total_seconds() > spec["late_grace_seconds"]
                if late and spec["late_policy"] in {"skip", "reschedule"}:
                    future = self._next(spec, due, current)
                    if spec["late_policy"] == "reschedule":
                        if spec["kind"] in {"daily", "monthly"}:
                            future = self._next(spec, due, current)
                        else:
                            delay = spec["interval_seconds"] if spec["kind"] == "interval" else spec["reschedule_seconds"]
                            future = current + timedelta(seconds=delay)
                    con.execute("UPDATE scheduler_scenarios SET next_due_at=?,status=?,version=version+1 WHERE id=?",
                                (_iso(future or due), "scheduled" if future else "completed", scenario["id"]))
                    continue
                token = new_id()
                until = _iso(current + timedelta(seconds=lease_seconds))
                if active:
                    run_id = active["id"]
                    con.execute("UPDATE scheduler_runs SET status='running',lease_token=?,lease_until=?,attempts=attempts+1 WHERE id=?", (token, until, run_id))
                else:
                    run_id = new_id()
                    version = scenario["version"] + 1
                    # run_latest сворачивает пропуски до последнего наступившего слота.
                    run_due = due
                    if late and spec["kind"] == "interval":
                        step = timedelta(seconds=spec["interval_seconds"])
                        run_due += step * ((current - due) // step)
                    elif late and spec["kind"] == "daily":
                        run_due = self._next(spec, due, current) - timedelta(days=1)
                    elif late and spec["kind"] == "monthly":
                        zone = _zone(spec["timezone"])
                        anchor = _dt(spec["initial_due_at"]).astimezone(zone)
                        following = self._next(spec, due, current).astimezone(zone)
                        run_due = _monthly_slot(anchor, following.year, following.month, -1)
                    con.execute("INSERT INTO scheduler_runs(id,scenario_id,version,due_at,status,lease_token,lease_until,available_at,attempts) VALUES(?,?,?,?,'running',?,?,?,1)",
                                (run_id, scenario["id"], version, _iso(run_due), token, until, _iso(current)))
                    con.execute("UPDATE scheduler_scenarios SET version=?,active_run_id=? WHERE id=?", (version, run_id, scenario["id"]))
                con.execute("UPDATE scheduler_scenarios SET status='running',snoozed_until=NULL WHERE id=?", (scenario["id"],))
                result.append(self._run(con, run_id))
        return result

    def health(self):
        with self.db.connection() as con:
            heartbeat = con.execute("SELECT value FROM scheduler_meta WHERE key='last_tick'").fetchone()
            counts = {row[0]: row[1] for row in con.execute("SELECT status,COUNT(*) FROM scheduler_scenarios GROUP BY status")}
            return {"schema_version": 1, "last_tick": heartbeat[0] if heartbeat else None,
                    "scenarios": counts}

    def _guard_run(self, con, run_id, lease_token, now):
        run = self._run(con, run_id)
        scenario = run["scenario"]
        if (run["status"] != "running" or scenario["status"] != "running" or
                scenario["active_run_id"] != run_id or scenario["version"] != run["version"] or
                run["lease_token"] != lease_token or _dt(run["lease_until"]) <= now):
            raise StaleRun("Запуск или lease уже не актуален")
        return run

    def validate_run(self, run_id, lease_token, *, now=None):
        with self.db.connection() as con:
            return self._guard_run(con, run_id, lease_token, _dt(now))

    def validate_delivery(self, run_id, version):
        """Проверка сохранённого outbox прямо перед отправкой."""
        with self.db.connection() as con:
            run = self._run(con, run_id)
            scenario = run["scenario"]
            return (run["version"] == version == scenario["version"] and
                    run["status"] in {"running", "done"} and
                    scenario["status"] not in {"cancelled", "paused", "snoozed"})

    def extend_lease(self, run_id, lease_token, *, seconds=300, now=None):
        current = _dt(now)
        if seconds <= 0:
            raise ValueError("seconds должен быть положительным")
        with self.db.transaction() as con:
            self._guard_run(con, run_id, lease_token, current)
            con.execute("UPDATE scheduler_runs SET lease_until=? WHERE id=?", (_iso(current + timedelta(seconds=seconds)), run_id))
            return self._run(con, run_id)

    def _advance(self, con, scenario, now, next_due_at=None):
        future = _dt(next_due_at) if next_due_at is not None else self._next(scenario["spec"], _dt(scenario["next_due_at"]), now)
        con.execute("UPDATE scheduler_scenarios SET status=?,next_due_at=?,snoozed_until=NULL,active_run_id=NULL WHERE id=?",
                    ("scheduled" if future else "completed", _iso(future or scenario["next_due_at"]), scenario["id"]))

    def complete(self, run_id, lease_token, *, awaiting_reply=False, result=None, now=None, next_due_at=None):
        """Подтверждение обработки/доставки, НЕ автоматическое согласие пользователя."""
        current = _dt(now)
        with self.db.transaction() as con:
            run = self._guard_run(con, run_id, lease_token, current)
            con.execute("UPDATE scheduler_runs SET status='done',completed_at=?,result=?,lease_token=NULL,lease_until=NULL WHERE id=?", (_iso(current), dumps(result), run_id))
            con.execute("UPDATE scheduler_scenarios SET last_run=? WHERE id=?", (_iso(current), run["scenario_id"]))
            if awaiting_reply:
                con.execute("UPDATE scheduler_scenarios SET status='awaiting_reply' WHERE id=?", (run["scenario_id"],))
            else:
                self._advance(con, run["scenario"], current, next_due_at)
            return self._scenario(con, run["scenario_id"])

    def release(self, run_id, lease_token, *, retry_at=None, now=None):
        current = _dt(now)
        retry = _dt(retry_at) if retry_at is not None else current
        if retry < current:
            raise ValueError("retry_at раньше now")
        with self.db.transaction() as con:
            run = self._guard_run(con, run_id, lease_token, current)
            con.execute("UPDATE scheduler_runs SET status='queued',available_at=?,lease_token=NULL,lease_until=NULL WHERE id=?", (_iso(retry), run_id))
            return self._scenario(con, run["scenario_id"])

    def _version(self, con, scenario_id, expected_version):
        scenario = self._scenario(con, scenario_id)
        if scenario["version"] != expected_version:
            raise StaleRun("Устаревшая версия сценария")
        return scenario

    def _invalidate(self, con, scenario):
        if scenario["active_run_id"]:
            con.execute("UPDATE scheduler_runs SET status='invalidated',lease_token=NULL,lease_until=NULL WHERE id=?", (scenario["active_run_id"],))
        con.execute("UPDATE scheduler_scenarios SET version=version+1,active_run_id=NULL WHERE id=?", (scenario["id"],))

    def snooze(self, scenario_id, until, *, expected_version, now=None):
        current, future = _dt(now), _dt(until)
        if future <= current:
            raise ValueError("Перенос должен быть в будущем")
        with self.db.transaction() as con:
            scenario = self._version(con, scenario_id, expected_version)
            if scenario["status"] == "cancelled":
                raise StaleRun("Сценарий отменён")
            self._invalidate(con, scenario)
            con.execute("UPDATE scheduler_scenarios SET status='snoozed',snoozed_until=? WHERE id=?", (_iso(future), scenario_id))
            return self._scenario(con, scenario_id)

    def cancel(self, scenario_id, *, expected_version, connection=None):
        return self._set_status(scenario_id, expected_version, "cancelled", connection=connection)

    def pause(self, scenario_id, *, expected_version, connection=None):
        return self._set_status(scenario_id, expected_version, "paused", connection=connection)

    def resume(self, scenario_id, *, expected_version):
        return self._set_status(scenario_id, expected_version, "scheduled")

    def _set_status(self, scenario_id, expected_version, status, *, connection=None):
        with (nullcontext(connection) if connection is not None else self.db.transaction()) as con:
            scenario = self._version(con, scenario_id, expected_version)
            if scenario["status"] == "cancelled":
                raise StaleRun("Отменённый сценарий нельзя возобновить")
            self._invalidate(con, scenario)
            con.execute("UPDATE scheduler_scenarios SET status=? WHERE id=?", (status, scenario_id))
            return self._scenario(con, scenario_id)

    def acknowledge_reply(self, scenario_id, *, expected_version, now=None, on_acknowledge=None):
        """Явный ответ владельца: завершить текущее событие и перейти к следующему."""
        with self.db.transaction() as con:
            scenario = self._version(con, scenario_id, expected_version)
            if scenario["status"] != "awaiting_reply":
                raise StaleRun("Нет ожидающего ответа")
            if on_acknowledge is not None:
                on_acknowledge(con, scenario)
            self._invalidate(con, scenario)
            self._advance(con, scenario, _dt(now))
            return self._scenario(con, scenario_id)

    def skip(self, scenario_id, *, expected_version, now=None):
        with self.db.transaction() as con:
            scenario = self._version(con, scenario_id, expected_version)
            if scenario["status"] in {"cancelled", "completed", "paused"}:
                raise StaleRun("Нет текущего события")
            self._invalidate(con, scenario)
            self._advance(con, scenario, _dt(now))
            return self._scenario(con, scenario_id)

    @staticmethod
    def callback(scenario_id, version, action):
        if (not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", scenario_id) or
                not isinstance(version, int) or version < 1 or
                action not in {"15m", "30m", "2h", "tomorrow", "time", "skip", "cancel", "done", "pause"}):
            raise ValueError("Некорректный callback")
        result = f"s:{scenario_id}:{version}:{action}"
        if len(result.encode()) > 64:
            raise ValueError("Callback длиннее 64 байт")
        return result

    def handle_callback(self, data, *, now=None, on_acknowledge=None):
        parts = data.split(":")
        if len(parts) != 4 or parts[0] != "s" or not parts[2].isdigit():
            raise ValueError("Некорректный callback")
        _, scenario_id, version, action = parts
        version = int(version)
        self.callback(scenario_id, version, action)
        # Даже кнопка уточнения времени должна проверить актуальность.
        with self.db.connection() as con:
            scenario = self._version(con, scenario_id, version)
        current = _dt(now)
        if action in {"15m", "30m", "2h"}:
            delay = {"15m": 15, "30m": 30, "2h": 120}[action]
            return self.snooze(scenario_id, current + timedelta(minutes=delay), expected_version=version, now=current)
        if action in {"tomorrow", "time"}:
            return {"status": "needs_time", "scenario_id": scenario_id, "version": version,
                    "date": (current.astimezone(_zone(scenario["spec"]["timezone"])) + timedelta(days=1)).date().isoformat() if action == "tomorrow" else None,
                    "question": "Во сколько по Самаре вернуться к этому?"}
        if action == "done":
            return self.acknowledge_reply(scenario_id, expected_version=version, now=current,
                                          on_acknowledge=on_acknowledge)
        if action == "skip":
            return self.skip(scenario_id, expected_version=version, now=current)
        return getattr(self, action)(scenario_id, expected_version=version)

    def defer_text(self, scenario_id, text, *, expected_version, now=None):
        """Детерминированно: через N минут/часов, завтра HH:MM или ISO с offset."""
        current = _dt(now)
        with self.db.connection() as con:
            scenario = self._version(con, scenario_id, expected_version)
        value = text.strip().lower()
        future = None
        relative = re.fullmatch(r"через (\d+) (минут(?:у|ы)?|час(?:а|ов)?)", value)
        tomorrow = re.fullmatch(r"завтра(?: в)? (\d{2}:\d{2})", value)
        if relative:
            amount = int(relative[1])
            future = current + timedelta(minutes=amount) if relative[2].startswith("мин") else current + timedelta(hours=amount)
        elif tomorrow:
            hour, minute = _clock(tomorrow[1])
            future = (current.astimezone(_zone(scenario["spec"]["timezone"])) + timedelta(days=1)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        else:
            try:
                future = _dt(text.strip())
            except (ValueError, TypeError):
                pass
        if future is None:
            return {"status": "needs_time", "scenario_id": scenario_id, "version": expected_version,
                    "question": "Когда вернуться к этому? Назови время по Самаре или интервал, например «через 30 минут»."}
        return self.snooze(scenario_id, future, expected_version=expected_version, now=current)
