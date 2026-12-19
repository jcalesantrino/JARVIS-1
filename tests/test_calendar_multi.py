import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from jarvis import (
    Appointment,
    CalendarService,
    EventBus,
    InMemoryCalendarProvider,
    MultiCalendarProvider,
)


def test_multi_calendar_provider_lists_and_routes_by_account() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        personal_appointment = Appointment(
            id="same-event-id",
            title="Personal appointment",
            start=start,
            end=start + timedelta(hours=1),
        )
        secondary_appointment = Appointment(
            id="same-event-id",
            title="Secondary appointment",
            start=start,
            end=start + timedelta(hours=1),
        )
        personal_provider = InMemoryCalendarProvider([personal_appointment])
        secondary_provider = InMemoryCalendarProvider([secondary_appointment])
        provider = MultiCalendarProvider(
            {
                "personal": personal_provider,
                "secondary": secondary_provider,
            },
            default_account="personal",
        )
        service = CalendarService(provider, EventBus())

        listed = await service.list(start, start + timedelta(days=1))

        assert [appointment.id for appointment in listed] == [
            "personal:same-event-id",
            "secondary:same-event-id",
        ]
        assert [appointment.calendar_id for appointment in listed] == [
            "personal:primary",
            "secondary:primary",
        ]

        updated = replace(listed[1], title="Updated secondary appointment")
        await service.update(updated)
        assert (
            await secondary_provider.list_appointments(start, start + timedelta(days=1))
        )[0].title == "Updated secondary appointment"
        assert (
            await personal_provider.list_appointments(start, start + timedelta(days=1))
        )[0].title == "Personal appointment"

        created = await service.create(
            Appointment(
                id="new-event",
                title="New personal appointment",
                start=start + timedelta(hours=2),
                end=start + timedelta(hours=3),
            )
        )
        assert created.id == "personal:new-event"
        assert len(
            await personal_provider.list_appointments(start, start + timedelta(days=1))
        ) == 2
        assert len(
            await secondary_provider.list_appointments(start, start + timedelta(days=1))
        ) == 1

        await service.delete("secondary:same-event-id", confirmed=True)
        assert (
            await secondary_provider.list_appointments(start, start + timedelta(days=1))
        ) == []
        assert (
            await personal_provider.list_appointments(start, start + timedelta(days=1))
        )[0].id == "same-event-id"

    asyncio.run(run())
