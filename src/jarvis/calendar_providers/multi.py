from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime

from ..calendar import Appointment, CalendarProvider


class MultiCalendarProvider:
    """Combines multiple calendars and routes writes to the selected account."""

    def __init__(
        self,
        providers: Mapping[str, CalendarProvider],
        *,
        default_account: str,
    ) -> None:
        if not providers:
            raise ValueError("At least one calendar provider is required")
        if default_account not in providers:
            raise ValueError("Default account must name a configured provider")
        if any(not re.fullmatch(r"[A-Za-z0-9_-]+", key) for key in providers):
            raise ValueError("Account keys must be alphanumeric")
        self.providers = dict(providers)
        self.default_account = default_account

    async def list_appointments(
        self,
        start: datetime,
        end: datetime,
    ) -> list[Appointment]:
        account_keys = list(self.providers)
        appointments_by_account = await asyncio.gather(
            *(
                self.providers[key].list_appointments(start, end)
                for key in account_keys
            )
        )
        appointments = [
            self._wrap(key, appointment)
            for key, account_appointments in zip(
                account_keys,
                appointments_by_account,
                strict=True,
            )
            for appointment in account_appointments
        ]
        return sorted(appointments, key=lambda appointment: appointment.start)

    async def create_appointment(self, appointment: Appointment) -> Appointment:
        account, calendar_id = self._account_from_calendar_id(
            appointment.calendar_id
        )
        created = await self.providers[account].create_appointment(
            replace(appointment, calendar_id=calendar_id)
        )
        return self._wrap(account, created)

    async def update_appointment(self, appointment: Appointment) -> Appointment:
        account, appointment_id = self._split_id(appointment.id)
        calendar_account, calendar_id = self._account_from_calendar_id(
            appointment.calendar_id
        )
        if calendar_account != account:
            raise ValueError("Appointment account does not match its calendar")
        updated = await self.providers[account].update_appointment(
            replace(
                appointment,
                id=appointment_id,
                calendar_id=calendar_id,
            )
        )
        return self._wrap(account, updated)

    async def delete_appointment(self, appointment_id: str) -> None:
        account, remote_id = self._split_id(appointment_id)
        await self.providers[account].delete_appointment(remote_id)

    def _account_from_calendar_id(self, calendar_id: str) -> tuple[str, str]:
        account, separator, remote_calendar_id = calendar_id.partition(":")
        if separator and account in self.providers:
            if not remote_calendar_id:
                raise ValueError("Calendar ID cannot be empty")
            return account, remote_calendar_id
        return self.default_account, calendar_id

    def _split_id(self, appointment_id: str) -> tuple[str, str]:
        account, separator, remote_id = appointment_id.partition(":")
        if not separator or account not in self.providers or not remote_id:
            raise ValueError("Appointment ID does not identify a configured account")
        return account, remote_id

    @staticmethod
    def _wrap(account: str, appointment: Appointment) -> Appointment:
        return replace(
            appointment,
            id=f"{account}:{appointment.id}",
            calendar_id=f"{account}:{appointment.calendar_id}",
        )
