import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from jarvis import (
    Appointment,
    CalendarService,
    Event,
    EventBus,
    InMemoryCalendarProvider,
    ReminderScheduler,
    SqliteReminderStateStore,
)


class RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[Event] = []

    async def __call__(self, event: Event) -> None:
        self.events.append(event)


def _scheduler(
    path: Path,
    appointment: Appointment,
    handler: RecordingNotifier,
) -> tuple[ReminderScheduler, SqliteReminderStateStore]:
    bus = EventBus()
    bus.subscribe("calendar.reminder.due", handler)
    state = SqliteReminderStateStore(path)
    calendar = CalendarService(InMemoryCalendarProvider([appointment]), bus)
    return ReminderScheduler(calendar, bus, state), state


def test_scheduler_persists_deliveries_and_avoids_duplicates(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        appointment = Appointment(
            id="appointment-1",
            title="Dentist",
            start=start,
            end=start + timedelta(hours=1),
            reminder_minutes=(15,),
        )
        handler = RecordingNotifier()
        path = tmp_path / "reminders.sqlite3"
        scheduler, _ = _scheduler(path, appointment, handler)

        due = await scheduler.run_once(now=start - timedelta(minutes=15))
        assert len(due) == 1
        assert len(handler.events) == 1

        restarted, state = _scheduler(path, appointment, handler)
        await restarted.run_once(now=start - timedelta(minutes=14))
        assert len(handler.events) == 1
        assert state.get_cursor() == start - timedelta(minutes=14)

    asyncio.run(run())


def test_scheduler_does_not_checkpoint_after_delivery_failure(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        appointment = Appointment(
            id="appointment-1",
            title="Dentist",
            start=start,
            end=start + timedelta(hours=1),
            reminder_minutes=(15,),
        )
        bus = EventBus()

        async def fail(_: Event) -> None:
            raise RuntimeError("notification failed")

        bus.subscribe("calendar.reminder.due", fail)
        state = SqliteReminderStateStore(tmp_path / "reminders.sqlite3")
        calendar = CalendarService(InMemoryCalendarProvider([appointment]), bus)
        scheduler = ReminderScheduler(calendar, bus, state)

        with pytest.raises(RuntimeError, match="notification failed"):
            await scheduler.run_once(now=start - timedelta(minutes=15))

        assert state.get_cursor() is None

    asyncio.run(run())


def test_scheduler_requires_positive_poll_interval(
    tmp_path: Path,
) -> None:
    bus = EventBus()
    calendar = CalendarService(InMemoryCalendarProvider(), bus)
    state = SqliteReminderStateStore(tmp_path / "reminders.sqlite3")
    for interval in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="positive"):
            ReminderScheduler(
                calendar,
                bus,
                state,
                poll_interval_seconds=interval,
            )


def test_scheduler_defaults_to_five_minute_polling(tmp_path: Path) -> None:
    bus = EventBus()
    calendar = CalendarService(InMemoryCalendarProvider(), bus)
    scheduler = ReminderScheduler(
        calendar,
        bus,
        SqliteReminderStateStore(tmp_path / "reminders.sqlite3"),
    )
    assert scheduler.poll_interval.total_seconds() == 300
