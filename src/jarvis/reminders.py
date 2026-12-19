from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Protocol

from .bus import Event, EventBus
from .calendar import MAX_REMINDER_MINUTES, Appointment, CalendarService

_LOGGER = logging.getLogger(__name__)
_MAX_CATCH_UP = timedelta(minutes=MAX_REMINDER_MINUTES)


class ReminderStateStore(Protocol):
    def get_cursor(self) -> datetime | None: ...

    def set_cursor(self, cursor: datetime) -> None: ...

    def was_sent(self, reminder_key: str) -> bool: ...

    def mark_sent(self, reminder_key: str, sent_at: datetime) -> None: ...


class SqliteReminderStateStore:
    def __init__(self, path: Path | str | None = None) -> None:
        if path is None:
            path = Path.home() / ".local/state/jarvis/reminders.sqlite3"
        elif not str(path).strip():
            raise ValueError("Reminder state path cannot be empty")
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._initialize()

    def get_cursor(self) -> datetime | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM scheduler_state WHERE key = 'cursor'"
            ).fetchone()
        return datetime.fromisoformat(row[0]) if row else None

    def set_cursor(self, cursor: datetime) -> None:
        if cursor.tzinfo is None or cursor.utcoffset() is None:
            raise ValueError("Reminder cursor must include a timezone")
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO scheduler_state (key, value) VALUES ('cursor', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (cursor.isoformat(),),
            )

    def was_sent(self, reminder_key: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM sent_reminders WHERE reminder_key = ?",
                (reminder_key,),
            ).fetchone()
        return row is not None

    def mark_sent(self, reminder_key: str, sent_at: datetime) -> None:
        if sent_at.tzinfo is None or sent_at.utcoffset() is None:
            raise ValueError("Reminder sent time must include a timezone")
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO sent_reminders (reminder_key, sent_at) "
                "VALUES (?, ?)",
                (reminder_key, sent_at.isoformat()),
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30)
        try:
            connection.execute("PRAGMA busy_timeout = 30000")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS scheduler_state ("
                "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS sent_reminders ("
                "reminder_key TEXT PRIMARY KEY, sent_at TEXT NOT NULL)"
            )
        if os.name == "posix":
            os.chmod(self.path, 0o600)


class ReminderScheduler:
    def __init__(
        self,
        calendar: CalendarService,
        event_bus: EventBus,
        state_store: ReminderStateStore,
        *,
        poll_interval_seconds: float = 300,
    ) -> None:
        if not math.isfinite(poll_interval_seconds) or poll_interval_seconds <= 0:
            raise ValueError("Reminder polling interval must be positive")
        self.calendar = calendar
        self.event_bus = event_bus
        self.state_store = state_store
        self.poll_interval = timedelta(seconds=poll_interval_seconds)

    async def run_once(
        self,
        now: datetime | None = None,
    ) -> list[tuple[Appointment, datetime]]:
        end = now or datetime.now(timezone.utc)
        if end.tzinfo is None or end.utcoffset() is None:
            raise ValueError("Reminder scheduler time must include a timezone")

        cursor = self.state_store.get_cursor()
        earliest = end - _MAX_CATCH_UP
        if cursor is None or cursor > end:
            start = max(end - self.poll_interval, earliest)
        else:
            start = max(cursor, earliest)

        due = await self.calendar.due_reminders(start, end)
        for appointment, reminder_at in due:
            reminder_key = json.dumps(
                [appointment.id, reminder_at.isoformat()],
                ensure_ascii=True,
                separators=(",", ":"),
            )
            if self.state_store.was_sent(reminder_key):
                continue
            await self.event_bus.publish(
                Event(
                    topic="calendar.reminder.due",
                    payload={
                        "appointment": appointment,
                        "reminder_at": reminder_at,
                    },
                )
            )
            self.state_store.mark_sent(reminder_key, end)

        self.state_store.set_cursor(end)
        return due

    async def run_forever(
        self,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        while stop_event is None or not stop_event.is_set():
            try:
                await self.run_once()
            except (OSError, RuntimeError, ValueError, sqlite3.Error):
                _LOGGER.exception(
                    "Calendar reminder check failed; it will retry after %.0f seconds",
                    self.poll_interval.total_seconds(),
                )

            if stop_event is None:
                await asyncio.sleep(self.poll_interval.total_seconds())
            else:
                try:
                    await asyncio.wait_for(
                        stop_event.wait(),
                        timeout=self.poll_interval.total_seconds(),
                    )
                except TimeoutError:
                    pass
