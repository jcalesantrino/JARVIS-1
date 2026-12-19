import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping

from jarvis import (
    Appointment,
    CalendarService,
    EventBus,
    InMemoryCalendarProvider,
    NtfyNotifier,
    ReminderScheduler,
    SqliteReminderStateStore,
    attach_calendar_reminders,
)


class FakeNtfyTransport:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def post(
        self,
        url: str,
        *,
        data: bytes,
        headers: Mapping[str, str],
    ) -> None:
        self.calls.append({"url": url, "data": data, "headers": dict(headers)})


def test_calendar_reminder_sends_ntfy_notification() -> None:
    async def run() -> None:
        transport = FakeNtfyTransport()
        notifier = NtfyNotifier(
            "jarvis-personal",
            server_url="https://ntfy.example.com/",
            token="secret",
            transport=transport,
        )
        bus = EventBus()
        attach_calendar_reminders(bus, notifier)

        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        appointment = Appointment(
            id="appointment-1",
            title="Dentist",
            start=start,
            end=start + timedelta(hours=1),
            location="Main Street",
            reminder_minutes=(15,),
        )
        service = CalendarService(InMemoryCalendarProvider([appointment]), bus)
        await service.publish_due_reminders(
            start - timedelta(minutes=15),
            start,
        )

        assert len(transport.calls) == 1
        call = transport.calls[0]
        assert call["url"] == "https://ntfy.example.com/jarvis-personal"
        assert call["headers"]["Authorization"] == "Bearer secret"
        assert call["headers"]["Title"] == "JARVIS Calendar Reminder"
        assert b"Dentist" in call["data"]
        assert b"Main Street" in call["data"]

    asyncio.run(run())


def test_reminder_worker_sends_ntfy_push_end_to_end(tmp_path: Path) -> None:
    async def run() -> None:
        transport = FakeNtfyTransport()
        notifier = NtfyNotifier(
            "jarvis-personal",
            transport=transport,
        )
        bus = EventBus()
        attach_calendar_reminders(bus, notifier)

        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        appointment = Appointment(
            id="gemini-event",
            title="Call the dentist",
            start=start,
            end=start + timedelta(hours=1),
            reminder_minutes=(15,),
        )
        calendar = CalendarService(
            InMemoryCalendarProvider([appointment]),
            bus,
        )
        state = SqliteReminderStateStore(tmp_path / "reminders.sqlite3")
        worker = ReminderScheduler(calendar, bus, state)
        due_at = start - timedelta(minutes=15)

        await worker.run_once(now=due_at)
        assert len(transport.calls) == 1
        assert b"Call the dentist" in transport.calls[0]["data"]

        await worker.run_once(now=due_at + timedelta(seconds=30))
        assert len(transport.calls) == 1

    asyncio.run(run())


def test_ntfy_topic_is_required_and_validated() -> None:
    try:
        NtfyNotifier("")
        raise AssertionError("Expected an empty topic to fail")
    except ValueError:
        pass

    try:
        NtfyNotifier("topic/with/slash")
        raise AssertionError("Expected a nested topic to fail")
    except ValueError:
        pass
