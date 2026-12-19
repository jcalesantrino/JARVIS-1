import asyncio
from datetime import datetime, timedelta, timezone

from jarvis import (
    Appointment,
    CalendarService,
    Event,
    EventBus,
    InMemoryCalendarProvider,
)


def test_publish_delivers_to_subscriber() -> None:
    async def run() -> None:
        bus = EventBus()
        received: list[Event] = []

        async def handler(event: Event) -> None:
            received.append(event)

        bus.subscribe("ping", handler)
        event = Event(topic="ping", payload={"ok": True})
        await bus.publish(event)

        assert received == [event]

    asyncio.run(run())


def test_publish_ignores_unrelated_topics() -> None:
    async def run() -> None:
        bus = EventBus()
        received: list[Event] = []

        async def handler(event: Event) -> None:
            received.append(event)

        bus.subscribe("ping", handler)
        await bus.publish(Event(topic="pong", payload={}))

        assert received == []

    asyncio.run(run())


def test_calendar_service_creates_and_publishes_appointment() -> None:
    async def run() -> None:
        bus = EventBus()
        provider = InMemoryCalendarProvider()
        service = CalendarService(provider, bus)
        events: list[Event] = []

        async def handler(event: Event) -> None:
            events.append(event)

        bus.subscribe("calendar.appointment.created", handler)
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        appointment = Appointment(
            id="appointment-1",
            title="Dentist",
            start=start,
            end=start + timedelta(hours=1),
        )

        assert await service.create(appointment) == appointment
        assert await service.list(start, start + timedelta(hours=2)) == [appointment]
        assert events[0].topic == "calendar.appointment.created"
        assert events[0].payload["appointment"] == appointment

    asyncio.run(run())


def test_calendar_service_detects_conflict() -> None:
    async def run() -> None:
        bus = EventBus()
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        existing = Appointment(
            id="existing",
            title="Meeting",
            start=start,
            end=start + timedelta(hours=1),
        )
        provider = InMemoryCalendarProvider([existing])
        service = CalendarService(provider, bus)
        conflict_events: list[Event] = []

        async def handler(event: Event) -> None:
            conflict_events.append(event)

        bus.subscribe("calendar.conflict", handler)
        proposed = Appointment(
            id="proposed",
            title="Call",
            start=start + timedelta(minutes=30),
            end=start + timedelta(minutes=90),
        )

        await service.create(proposed)

        assert conflict_events
        assert conflict_events[0].payload["conflicts"] == [existing]

    asyncio.run(run())


def test_due_reminders() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        appointment = Appointment(
            id="appointment-1",
            title="Dentist",
            start=start,
            end=start + timedelta(hours=1),
            reminder_minutes=(30, 15),
        )
        service = CalendarService(
            InMemoryCalendarProvider([appointment]),
            EventBus(),
        )

        due = await service.due_reminders(
            start - timedelta(minutes=30),
            start - timedelta(minutes=15),
        )

        assert due == [
            (appointment, start - timedelta(minutes=30)),
            (appointment, start - timedelta(minutes=15)),
        ]

    asyncio.run(run())


def test_due_reminders_publish_events() -> None:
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
        service = CalendarService(InMemoryCalendarProvider([appointment]), bus)
        events: list[Event] = []

        async def handler(event: Event) -> None:
            events.append(event)

        bus.subscribe("calendar.reminder.due", handler)
        due = await service.publish_due_reminders(
            start - timedelta(minutes=15),
            start,
        )

        assert len(due) == 1
        assert events[0].payload["appointment"] == appointment

    asyncio.run(run())


def test_appointment_requires_timezone_aware_times() -> None:
    start = datetime(2026, 12, 20, 9, 0)

    try:
        Appointment(
            id="appointment-1",
            title="Dentist",
            start=start,
            end=start + timedelta(hours=1),
        )
    except ValueError as error:
        assert "timezone" in str(error)
    else:
        raise AssertionError("Expected naive appointment times to be rejected")


def test_calendar_service_updates_and_deletes_appointment() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        appointment = Appointment(
            id="appointment-1",
            title="Dentist",
            start=start,
            end=start + timedelta(hours=1),
        )
        provider = InMemoryCalendarProvider([appointment])
        service = CalendarService(provider, EventBus())
        updated = Appointment(
            id=appointment.id,
            title="Dentist appointment",
            start=start,
            end=start + timedelta(hours=1),
        )

        assert await service.update(updated) == updated
        assert await service.list(start, start + timedelta(hours=2)) == [updated]

        try:
            await service.delete(updated.id, confirmed=False)
        except PermissionError:
            pass
        else:
            raise AssertionError("Expected unconfirmed deletion to be rejected")

        assert await service.list(start, start + timedelta(hours=2)) == [updated]

        await service.delete(updated.id, confirmed=True)

        assert await service.list(start, start + timedelta(hours=2)) == []

    asyncio.run(run())
