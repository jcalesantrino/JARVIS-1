from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from ..calendar import Appointment, DEFAULT_REMINDER_MINUTES
from ._http import (
    AccessTokenProvider,
    JsonHttpTransport,
    JsonObject,
    UrlLibJsonTransport,
)

_BASE_URL = "https://www.googleapis.com/calendar/v3"


class GoogleCalendarProvider:
    def __init__(
        self,
        token_provider: AccessTokenProvider,
        *,
        calendar_id: str = "primary",
        transport: JsonHttpTransport | None = None,
    ) -> None:
        if not calendar_id:
            raise ValueError("Google Calendar ID cannot be empty")
        self.token_provider = token_provider
        self.calendar_id = calendar_id
        self.transport = transport or UrlLibJsonTransport()

    async def list_appointments(
        self, start: datetime, end: datetime
    ) -> list[Appointment]:
        params = {
            "timeMin": _utc_isoformat(start),
            "timeMax": _utc_isoformat(end),
            "singleEvents": "true",
            "orderBy": "startTime",
            "timeZone": "UTC",
        }
        url = f"{_BASE_URL}/calendars/{quote(self.calendar_id, safe='')}/events"
        appointments: list[Appointment] = []
        while True:
            result = await self._request("GET", url, params=params)
            appointments.extend(
                _appointment_from_google(item, self.calendar_id)
                for item in result.get("items", [])
                if isinstance(item, dict) and item.get("status") != "cancelled"
            )
            page_token = result.get("nextPageToken")
            if not page_token:
                return appointments
            params["pageToken"] = str(page_token)

    async def create_appointment(self, appointment: Appointment) -> Appointment:
        result = await self._request(
            "POST",
            self._events_url(),
            json_body=_google_event_body(appointment),
        )
        return _appointment_from_google(result, self.calendar_id)

    async def update_appointment(self, appointment: Appointment) -> Appointment:
        result = await self._request(
            "PATCH",
            f"{self._events_url()}/{quote(appointment.id, safe='')}",
            json_body=_google_event_body(appointment),
        )
        return _appointment_from_google(result, self.calendar_id)

    async def delete_appointment(self, appointment_id: str) -> None:
        await self._request(
            "DELETE",
            f"{self._events_url()}/{quote(appointment_id, safe='')}",
        )

    def _events_url(self) -> str:
        calendar = quote(self.calendar_id, safe="")
        return f"{_BASE_URL}/calendars/{calendar}/events"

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
            headers={"Authorization": f"Bearer {token}"},
            params=params,
            json_body=json_body,
        )
        return result or {}


def _google_event_body(appointment: Appointment) -> JsonObject:
    if len(appointment.reminder_minutes) > 5:
        raise ValueError("Google Calendar supports at most 5 event reminders")
    return {
        "summary": appointment.title,
        "location": appointment.location,
        "description": appointment.notes,
        "start": {
            "dateTime": _utc_isoformat(appointment.start),
            "timeZone": "UTC",
        },
        "end": {
            "dateTime": _utc_isoformat(appointment.end),
            "timeZone": "UTC",
        },
        "reminders": {
            "useDefault": False,
            "overrides": [
                {"method": "popup", "minutes": minutes}
                for minutes in appointment.reminder_minutes
            ],
        },
    }


def _appointment_from_google(
    event: dict[str, Any],
    calendar_id: str,
) -> Appointment:
    start = _google_datetime(event.get("start", {}))
    end = _google_datetime(event.get("end", {}))
    reminders = event.get("reminders", {})
    overrides = reminders.get("overrides", []) if isinstance(reminders, dict) else []
    reminder_minutes = tuple(
        int(item["minutes"])
        for item in overrides
        if isinstance(item, dict) and "minutes" in item
    )
    if not reminder_minutes and (
        not isinstance(reminders, dict)
        or reminders.get("useDefault", True) is not False
    ):
        reminder_minutes = (DEFAULT_REMINDER_MINUTES,)
    return Appointment(
        id=str(event["id"]),
        title=str(event.get("summary") or "Untitled appointment"),
        start=start,
        end=end,
        calendar_id=calendar_id,
        location=str(event.get("location") or ""),
        notes=str(event.get("description") or ""),
        reminder_minutes=reminder_minutes,
    )


def _google_datetime(value: dict[str, Any]) -> datetime:
    if "dateTime" in value:
        parsed = datetime.fromisoformat(str(value["dateTime"]).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("Google Calendar returned a dateTime without a timezone")
        return parsed
    if "date" in value:
        return datetime.fromisoformat(str(value["date"])).replace(tzinfo=timezone.utc)
    raise ValueError("Google Calendar event is missing its start or end time")


def _utc_isoformat(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Calendar request times must include a timezone")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
