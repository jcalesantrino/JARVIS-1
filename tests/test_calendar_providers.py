import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from jarvis import (
    Appointment,
    GoogleCalendarProvider,
    OutlookCalendarProvider,
)


class FakeTokenProvider:
    async def get_access_token(self) -> str:
        return "test-token"


class FakeTransport:
    def __init__(self, *responses: dict[str, Any] | None) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "params": params,
                "json_body": json_body,
            }
        )
        return self.responses.pop(0)


def test_google_calendar_provider_lists_across_pages() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        event = {
            "id": "google-event",
            "summary": "Dentist",
            "start": {"dateTime": "2026-12-20T09:00:00Z"},
            "end": {"dateTime": "2026-12-20T10:00:00Z"},
            "reminders": {"overrides": [{"minutes": 15}]},
        }
        transport = FakeTransport(
            {"items": [event], "nextPageToken": "next-page"},
            {"items": []},
        )
        provider = GoogleCalendarProvider(FakeTokenProvider(), transport=transport)

        appointments = await provider.list_appointments(
            start,
            start + timedelta(days=1),
        )

        assert len(appointments) == 1
        assert appointments[0].id == "google-event"
        assert appointments[0].reminder_minutes == (15,)
        assert transport.calls[0]["headers"]["Authorization"] == "Bearer test-token"
        assert transport.calls[1]["params"]["pageToken"] == "next-page"

    asyncio.run(run())


def test_google_calendar_uses_jarvis_default_when_event_inherits_reminders() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        event = {
            "id": "gemini-event",
            "summary": "Call the dentist",
            "start": {"dateTime": "2026-12-20T09:00:00Z"},
            "end": {"dateTime": "2026-12-20T10:00:00Z"},
            "reminders": {"useDefault": True},
        }
        provider = GoogleCalendarProvider(
            FakeTokenProvider(),
            transport=FakeTransport({"items": [event]}),
        )

        appointments = await provider.list_appointments(
            start - timedelta(hours=1),
            start + timedelta(hours=1),
        )

        assert appointments[0].reminder_minutes == (15,)

    asyncio.run(run())


def test_google_calendar_respects_explicitly_disabled_reminders() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        event = {
            "id": "no-reminder-event",
            "summary": "Focus time",
            "start": {"dateTime": "2026-12-20T09:00:00Z"},
            "end": {"dateTime": "2026-12-20T10:00:00Z"},
            "reminders": {"useDefault": False, "overrides": []},
        }
        provider = GoogleCalendarProvider(
            FakeTokenProvider(),
            transport=FakeTransport({"items": [event]}),
        )

        appointments = await provider.list_appointments(
            start - timedelta(hours=1),
            start + timedelta(hours=1),
        )

        assert appointments[0].reminder_minutes == ()

    asyncio.run(run())


def test_google_calendar_provider_creates_event_payload() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        appointment = Appointment(
            id="local-id",
            title="Dentist",
            start=start,
            end=start + timedelta(hours=1),
            location="Clinic",
            notes="Bring paperwork",
        )
        transport = FakeTransport(
            {
                "id": "google-id",
                "summary": "Dentist",
                "start": {"dateTime": "2026-12-20T09:00:00Z"},
                "end": {"dateTime": "2026-12-20T10:00:00Z"},
            }
        )
        provider = GoogleCalendarProvider(FakeTokenProvider(), transport=transport)

        created = await provider.create_appointment(appointment)

        assert created.id == "google-id"
        assert transport.calls[0]["json_body"]["location"] == "Clinic"
        assert transport.calls[0]["json_body"]["reminders"]["overrides"] == [
            {"method": "popup", "minutes": 15}
        ]

    asyncio.run(run())


def test_outlook_calendar_provider_uses_utc_and_maps_event() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        transport = FakeTransport(
            {
                "value": [
                    {
                        "id": "outlook-event",
                        "subject": "Dentist",
                        "start": {"dateTime": "2026-12-20T09:00:00", "timeZone": "UTC"},
                        "end": {"dateTime": "2026-12-20T10:00:00", "timeZone": "UTC"},
                        "isReminderOn": True,
                        "reminderMinutesBeforeStart": 30,
                        "location": {"displayName": "Clinic"},
                        "body": {"content": "Bring paperwork"},
                    }
                ]
            }
        )
        provider = OutlookCalendarProvider(FakeTokenProvider(), transport=transport)

        appointments = await provider.list_appointments(
            start,
            start + timedelta(days=1),
        )

        assert appointments[0].start == start
        assert appointments[0].reminder_minutes == (30,)
        assert appointments[0].location == "Clinic"
        assert appointments[0].calendar_id == "primary"
        assert transport.calls[0]["params"]["startDateTime"].endswith("Z")
        assert transport.calls[0]["headers"]["Prefer"] == 'outlook.timezone="UTC"'

    asyncio.run(run())


def test_outlook_calendar_provider_creates_event_payload() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        appointment = Appointment(
            id="local-id",
            title="Dentist",
            start=start,
            end=start + timedelta(hours=1),
            reminder_minutes=(15,),
        )
        transport = FakeTransport(
            {
                "id": "outlook-id",
                "subject": "Dentist",
                "start": {"dateTime": "2026-12-20T09:00:00", "timeZone": "UTC"},
                "end": {"dateTime": "2026-12-20T10:00:00", "timeZone": "UTC"},
            }
        )
        provider = OutlookCalendarProvider(FakeTokenProvider(), transport=transport)

        created = await provider.create_appointment(appointment)

        assert created.id == "outlook-id"
        assert transport.calls[0]["json_body"]["isReminderOn"] is True
        assert transport.calls[0]["json_body"]["reminderMinutesBeforeStart"] == 15
        assert transport.calls[0]["json_body"]["start"]["timeZone"] == "UTC"

    asyncio.run(run())


def test_outlook_calendar_provider_rejects_multiple_reminders() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        appointment = Appointment(
            id="appointment",
            title="Dentist",
            start=start,
            end=start + timedelta(hours=1),
            reminder_minutes=(30, 15),
        )
        provider = OutlookCalendarProvider(
            FakeTokenProvider(),
            transport=FakeTransport(),
        )

        try:
            await provider.create_appointment(appointment)
        except ValueError as error:
            assert "one reminder" in str(error)
        else:
            raise AssertionError("Expected multiple Outlook reminders to be rejected")

    asyncio.run(run())


def test_outlook_calendar_provider_rejects_untrusted_pagination_url() -> None:
    async def run() -> None:
        start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
        transport = FakeTransport(
            {"value": [], "@odata.nextLink": "https://example.com/steal-token"}
        )
        provider = OutlookCalendarProvider(FakeTokenProvider(), transport=transport)

        try:
            await provider.list_appointments(start, start + timedelta(days=1))
        except ValueError as error:
            assert "pagination URL" in str(error)
        else:
            raise AssertionError("Expected untrusted pagination URL to be rejected")
        assert len(transport.calls) == 1

    asyncio.run(run())
