from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from .bus import Event, EventBus
from .calendar import Appointment


class NtfyTransport(Protocol):
    async def post(
        self,
        url: str,
        *,
        data: bytes,
        headers: Mapping[str, str],
    ) -> None: ...


class UrlLibNtfyTransport:
    async def post(
        self,
        url: str,
        *,
        data: bytes,
        headers: Mapping[str, str],
    ) -> None:
        await asyncio.to_thread(self._post_sync, url, data, headers)

    @staticmethod
    def _post_sync(
        url: str,
        data: bytes,
        headers: Mapping[str, str],
    ) -> None:
        request = Request(
            url,
            data=data,
            headers=dict(headers),
            method="POST",
        )
        try:
            with urlopen(request, timeout=30):
                pass
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"Ntfy returned HTTP {error.code}: {detail}"
            ) from error
        except URLError as error:
            raise RuntimeError(
                f"Ntfy request failed: {error.reason}"
            ) from error


class NtfyNotifier:
    def __init__(
        self,
        topic: str,
        *,
        server_url: str = "https://ntfy.sh",
        token: str | None = None,
        priority: str = "default",
        transport: NtfyTransport | None = None,
    ) -> None:
        topic = topic.strip()
        if not topic or "/" in topic or "?" in topic or "#" in topic:
            raise ValueError("Ntfy topic must be a non-empty URL-safe name")

        server = urlsplit(server_url.strip())
        if server.scheme not in ("http", "https") or not server.netloc:
            raise ValueError("Ntfy server URL must use http or https")
        if server.query or server.fragment:
            raise ValueError("Ntfy server URL cannot contain a query or fragment")

        self.topic = topic
        self.server_url = server_url.rstrip("/")
        self.token = token
        self.priority = priority
        self.transport = transport or UrlLibNtfyTransport()

    async def publish(
        self,
        title: str,
        message: str,
        *,
        tags: tuple[str, ...] = (),
    ) -> None:
        headers = {
            "Title": title,
            "Priority": self.priority,
            "Content-Type": "text/plain",
        }
        if tags:
            headers["Tags"] = ",".join(tags)
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        await self.transport.post(
            f"{self.server_url}/{quote(self.topic, safe='')}",
            data=message.encode("utf-8"),
            headers=headers,
        )


def attach_calendar_reminders(
    event_bus: EventBus,
    notifier: NtfyNotifier,
) -> None:
    async def send_reminder(event: Event) -> None:
        appointment = event.payload["appointment"]
        reminder_at = event.payload["reminder_at"]
        if not isinstance(appointment, Appointment):
            raise TypeError("calendar.reminder.due requires an Appointment")

        start = appointment.start.isoformat(timespec="minutes")
        if appointment.location:
            message = (
                f"{appointment.title} starts at {start}\n"
                f"Location: {appointment.location}"
            )
        else:
            message = f"{appointment.title} starts at {start}"

        await notifier.publish(
            "JARVIS Calendar Reminder",
            message,
            tags=("calendar", "alarm_clock"),
        )

    event_bus.subscribe("calendar.reminder.due", send_reminder)
