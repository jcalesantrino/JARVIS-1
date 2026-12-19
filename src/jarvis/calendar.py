from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Protocol

from .bus import Event, EventBus

MAX_REMINDER_MINUTES = 24 * 60
DEFAULT_REMINDER_MINUTES = 15


@dataclass(frozen=True)
class Appointment:
    id: str
    title: str
    start: datetime
    end: datetime
    calendar_id: str = "primary"
    location: str = ""
    notes: str = ""
    reminder_minutes: tuple[int, ...] = (DEFAULT_REMINDER_MINUTES,)

    def __post_init__(self) -> None:
        if not self.title.strip():
            raise ValueError("Appointment title cannot be empty")
        if not _is_aware(self.start) or not _is_aware(self.end):
            raise ValueError("Appointment times must include a timezone")
        if self.end <= self.start:
            raise ValueError("Appointment end must be after its start")
        if not all(
            0 <= minutes <= MAX_REMINDER_MINUTES
            for minutes in self.reminder_minutes
        ):
            raise ValueError("Reminder minutes must be between 0 and 1440")


def _is_aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


class CalendarProvider(Protocol):
    async def list_appointments(
        self, start: datetime, end: datetime
    ) -> list[Appointment]: ...

    async def create_appointment(self, appointment: Appointment) -> Appointment: ...

    async def update_appointment(self, appointment: Appointment) -> Appointment: ...

    async def delete_appointment(self, appointment_id: str) -> None: ...


class InMemoryCalendarProvider:
    def __init__(self, appointments: list[Appointment] | None = None) -> None:
        self._appointments = {
            appointment.id: appointment for appointment in appointments or []
        }

    async def list_appointments(
        self, start: datetime, end: datetime
    ) -> list[Appointment]:
        return sorted(
            (
                appointment
                for appointment in self._appointments.values()
                if appointment.start < end and appointment.end > start
            ),
            key=lambda appointment: appointment.start,
        )

    async def create_appointment(self, appointment: Appointment) -> Appointment:
        if appointment.id in self._appointments:
            raise ValueError(f"Appointment {appointment.id} already exists")
        self._appointments[appointment.id] = appointment
        return appointment

    async def update_appointment(self, appointment: Appointment) -> Appointment:
        if appointment.id not in self._appointments:
            raise KeyError(f"Appointment {appointment.id} does not exist")
        self._appointments[appointment.id] = appointment
        return appointment

    async def delete_appointment(self, appointment_id: str) -> None:
        if appointment_id not in self._appointments:
            raise KeyError(f"Appointment {appointment_id} does not exist")
        del self._appointments[appointment_id]


class CalendarService:
    def __init__(
        self,
        provider: CalendarProvider,
        event_bus: EventBus,
    ) -> None:
        self.provider = provider
        self.event_bus = event_bus

    async def create(self, appointment: Appointment) -> Appointment:
        conflicts = await self.find_conflicts(appointment)
        if conflicts:
            await self.event_bus.publish(
                Event(
                    topic="calendar.conflict",
                    payload={
                        "appointment": appointment,
                        "conflicts": conflicts,
                    },
                )
            )
        saved = await self.provider.create_appointment(appointment)
        await self.event_bus.publish(
            Event(topic="calendar.appointment.created", payload={"appointment": saved})
        )
        return saved

    async def update(self, appointment: Appointment) -> Appointment:
        conflicts = await self.find_conflicts(appointment)
        if conflicts:
            await self.event_bus.publish(
                Event(
                    topic="calendar.conflict",
                    payload={
                        "appointment": appointment,
                        "conflicts": conflicts,
                    },
                )
            )
        saved = await self.provider.update_appointment(appointment)
        await self.event_bus.publish(
            Event(topic="calendar.appointment.updated", payload={"appointment": saved})
        )
        return saved

    async def delete(self, appointment_id: str, *, confirmed: bool) -> None:
        if confirmed is not True:
            raise PermissionError("Appointment deletion requires explicit confirmation")
        await self.provider.delete_appointment(appointment_id)
        await self.event_bus.publish(
            Event(
                topic="calendar.appointment.deleted",
                payload={"appointment_id": appointment_id},
            )
        )

    async def list(
        self,
        start: datetime,
        end: datetime,
    ) -> list[Appointment]:
        _validate_range(start, end)
        return await self.provider.list_appointments(start, end)

    async def find_conflicts(
        self,
        appointment: Appointment,
    ) -> list[Appointment]:
        appointments = await self.provider.list_appointments(
            appointment.start, appointment.end
        )
        return [
            existing
            for existing in appointments
            if existing.id != appointment.id
        ]

    async def due_reminders(
        self,
        start: datetime,
        end: datetime,
    ) -> list[tuple[Appointment, datetime]]:
        _validate_range(start, end)
        appointments = await self.provider.list_appointments(
            start - timedelta(minutes=MAX_REMINDER_MINUTES),
            end + timedelta(minutes=MAX_REMINDER_MINUTES, microseconds=1),
        )
        due: list[tuple[Appointment, datetime]] = []
        for appointment in appointments:
            for minutes in appointment.reminder_minutes:
                reminder_at = appointment.start - timedelta(minutes=minutes)
                if start <= reminder_at <= end:
                    due.append((appointment, reminder_at))
        return sorted(due, key=lambda item: item[1])

    async def publish_due_reminders(
        self,
        start: datetime,
        end: datetime,
    ) -> list[tuple[Appointment, datetime]]:
        due = await self.due_reminders(start, end)
        for appointment, reminder_at in due:
            await self.event_bus.publish(
                Event(
                    topic="calendar.reminder.due",
                    payload={
                        "appointment": appointment,
                        "reminder_at": reminder_at,
                    },
                )
            )
        return due


def _validate_range(start: datetime, end: datetime) -> None:
    if not _is_aware(start) or not _is_aware(end):
        raise ValueError("Calendar query times must include a timezone")
    if end <= start:
        raise ValueError("Calendar query end must be after its start")
