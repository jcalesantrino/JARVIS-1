from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path
from typing import Mapping

from . import (
    CalendarService,
    EventBus,
    FileOAuthTokenStore,
    GoogleCalendarProvider,
    MultiCalendarProvider,
    NtfyNotifier,
    OAuthTokenProvider,
    SqliteReminderStateStore,
    attach_calendar_reminders,
    google_oauth_config,
)
from .calendar_cli import _environment
from .calendar_providers.oauth import PasteBackAuthorization
from .reminders import ReminderScheduler


def _create_calendar_service(values: Mapping[str, str]) -> CalendarService:
    required = (
        "GOOGLE_OAUTH_CLIENT_ID",
        "GOOGLE_PRIMARY_ACCOUNT_EMAIL",
        "GOOGLE_SECONDARY_ACCOUNT_EMAIL",
    )
    missing = [key for key in required if not values.get(key, "").strip()]
    if missing:
        raise ValueError(
            "Set these values in .env before starting reminders: "
            + ", ".join(missing)
        )

    client_id = values["GOOGLE_OAUTH_CLIENT_ID"].strip()
    client_secret = values.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip() or None
    calendar_id = values.get("GOOGLE_CALENDAR_ID", "primary").strip()
    if not calendar_id:
        raise ValueError("GOOGLE_CALENDAR_ID cannot be empty")
    oauth_directory = Path(
        values.get("JARVIS_OAUTH_TOKEN_DIR", "~/.config/jarvis/oauth")
    ).expanduser()
    token_store = FileOAuthTokenStore(oauth_directory)

    accounts = {
        "personal": values["GOOGLE_PRIMARY_ACCOUNT_EMAIL"].strip(),
        "secondary": values["GOOGLE_SECONDARY_ACCOUNT_EMAIL"].strip(),
    }
    if accounts["personal"].casefold() == accounts["secondary"].casefold():
        raise ValueError("Primary and secondary Google account emails must differ")

    paste_back_enabled = values.get("JARVIS_OAUTH_PASTE_BACK", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }

    def _paste_back(name: str) -> PasteBackAuthorization | None:
        if not paste_back_enabled:
            return None
        variable = f"GOOGLE_{'PRIMARY' if name == 'personal' else 'SECONDARY'}_AUTH_RESPONSE"
        return PasteBackAuthorization(
            variable,
            lambda: values.get(variable, ""),
        )

    providers = {
        name: GoogleCalendarProvider(
            OAuthTokenProvider(
                google_oauth_config(
                    client_id,
                    client_secret,
                    expected_email=email,
                ),
                store=token_store,
                paste_back=_paste_back(name),
            ),
            calendar_id=calendar_id,
        )
        for name, email in accounts.items()
    }
    return CalendarService(
        MultiCalendarProvider(providers, default_account="personal"),
        EventBus(),
    )


async def _run(values: Mapping[str, str]) -> None:
    topic = values.get("NTFY_TOPIC", "").strip()
    if not topic:
        raise ValueError("Set NTFY_TOPIC in .env before starting reminders")

    try:
        poll_interval = float(values.get("JARVIS_REMINDER_POLL_SECONDS", "300"))
    except ValueError as error:
        raise ValueError("JARVIS_REMINDER_POLL_SECONDS must be a number") from error

    state_path = Path(
        values.get(
            "JARVIS_REMINDER_STATE_PATH",
            "~/.local/state/jarvis/reminders.sqlite3",
        )
    ).expanduser()

    calendar = _create_calendar_service(values)
    bus = calendar.event_bus
    notifier = NtfyNotifier(
        topic,
        server_url=values.get("NTFY_SERVER_URL", "https://ntfy.sh"),
        token=values.get("NTFY_TOKEN") or None,
        priority=values.get("NTFY_PRIORITY", "default"),
    )
    attach_calendar_reminders(bus, notifier)
    scheduler = ReminderScheduler(
        calendar,
        bus,
        SqliteReminderStateStore(state_path),
        poll_interval_seconds=poll_interval,
    )
    _LOGGER.info("Starting calendar reminder worker")
    await scheduler.run_forever()


_LOGGER = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    try:
        asyncio.run(_run(_environment()))
    except (OSError, ValueError) as error:
        raise SystemExit(f"Could not start JARVIS reminders: {error}") from error


if __name__ == "__main__":
    main()
