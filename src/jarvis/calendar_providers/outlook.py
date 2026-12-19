from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlsplit

from ..calendar import Appointment
from ._http import (
    AccessTokenProvider,
    JsonHttpTransport,
    JsonObject,
    UrlLibJsonTransport,
)

_BASE_URL = "https://graph.microsoft.com/v1.0"


class OutlookCalendarProvider:
    def __init__(
        self,
        token_provider: AccessTokenProvider,
        *,
        calendar_id: str = "primary",
        transport: JsonHttpTransport | None = None,
    ) -> None:
        if not calendar_id:
            raise ValueError("Outlook calendar ID cannot be empty")
        self.token_provider = token_provider
        self.calendar_id = calendar_id
        self.transport = transport or UrlLibJsonTransport()

    async def list_appointments(
        self, start: datetime, end: datetime
    ) -> list[Appointment]:
        params = {
            "startDateTime": _utc_isoformat(start),
            "endDateTime": _utc_isoformat(end),
        }
        appointments: list[Appointment] = []
        url = self._calendar_view_url()
        while True:
            result = await self._request("GET", url, params=params)
            appointments.extend(
                _appointment_from_outlook(item, self.calendar_id)
                for item in result.get("value", [])
                if isinstance(item, dict) and not item.get("isCancelled", False)
            )
            next_link = result.get("@odata.nextLink")
            if not next_link:
                return appointments
            _validate_next_link(str(next_link))
            url = str(next_link)
            params = {}

    async def create_appointment(self, appointment: Appointment) -> Appointment:
        result = await self._request(
            "POST",
            self._events_url(),
            json_body=_outlook_event_body(appointment),
        )
        return _appointment_from_outlook(result, self.calendar_id)

    async def update_appointment(self, appointment: Appointment) -> Appointment:
        result = await self._request(
            "PATCH",
            f"{self._events_url()}/{quote(appointment.id, safe='')}",
            json_body=_outlook_event_body(appointment),
        )
        return _appointment_from_outlook(result, self.calendar_id)

    async def delete_appointment(self, appointment_id: str) -> None:
        await self._request(
            "DELETE",
            f"{self._events_url()}/{quote(appointment_id, safe='')}",
        )

    def _events_url(self) -> str:
        if self.calendar_id == "primary":
            return f"{_BASE_URL}/me/events"
        calendar = quote(self.calendar_id, safe="")
        return f"{_BASE_URL}/me/calendars/{calendar}/events"

    def _calendar_view_url(self) -> str:
        if self.calendar_id == "primary":
            return f"{_BASE_URL}/me/calendarView"
        calendar = quote(self.calendar_id, safe="")
        return f"{_BASE_URL}/me/calendars/{calendar}/calendarView"

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json_body: JsonObject | None = None,
    ) -> JsonObject:
        token = await self.token_provider.get_access_token()
        result = await self.transport.request(
            method,
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Prefer": 'outlook.timezone="UTC"',
            },
            params=params,
            json_body=json_body,
        )
        return result or {}


def _outlook_event_body(appointment: Appointment) -> JsonObject:
    if len(appointment.reminder_minutes) > 1:
        raise ValueError("Outlook supports one reminder per event")
    reminder_minutes = (
        appointment.reminder_minutes[0] if appointment.reminder_minutes else 0
    )
    return {
        "subject": appointment.title,
        "body": {"contentType": "text", "content": appointment.notes},
        "start": {
            "dateTime": _utc_naive_isoformat(appointment.start),
            "timeZone": "UTC",
        },
        "end": {
            "dateTime": _utc_naive_isoformat(appointment.end),
            "timeZone": "UTC",
        },
        "location": {"displayName": appointment.location},
        "isReminderOn": bool(appointment.reminder_minutes),
        "reminderMinutesBeforeStart": reminder_minutes,
    }


def _appointment_from_outlook(
    event: dict[str, Any],
    calendar_id: str,
) -> Appointment:
    start = _outlook_datetime(event.get("start", {}))
    end = _outlook_datetime(event.get("end", {}))
    reminders = ()
    if event.get("isReminderOn"):
        reminders = (int(event.get("reminderMinutesBeforeStart", 15)),)
    location = event.get("location", {})
    body = event.get("body", {})
    return Appointment(
        id=str(event["id"]),
        title=str(event.get("subject") or "Untitled appointment"),
        start=start,
        end=end,
        calendar_id=calendar_id,
        location=str(location.get("displayName") or "")
        if isinstance(location, dict)
        else "",
        notes=str(body.get("content") or "") if isinstance(body, dict) else "",
        reminder_minutes=reminders,
    )


def _outlook_datetime(value: dict[str, Any]) -> datetime:
    if "dateTime" not in value:
        raise ValueError("Outlook event is missing its start or end time")
    parsed = datetime.fromisoformat(str(value["dateTime"]).replace("Z", "+00:00"))
    timezone_name = str(value.get("timeZone", "UTC"))
    if parsed.tzinfo is None:
        if timezone_name not in {"UTC", "Etc/UTC", "GMT"}:
            raise ValueError(
                "Outlook returned a local time despite requesting UTC"
            )
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _utc_isoformat(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Calendar request times must include a timezone")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _utc_naive_isoformat(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(tzinfo=None).isoformat()


def _validate_next_link(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() != "graph.microsoft.com":
        raise ValueError("Outlook returned an unexpected pagination URL")
