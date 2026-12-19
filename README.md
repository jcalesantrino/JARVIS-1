# JARVIS-1

Event-driven personal assistant core in Python.

## Project Structure

```text
src/
  jarvis/
    __init__.py
    bus.py
    calendar.py
    calendar_providers/
      google.py
      oauth.py
      outlook.py
pyproject.toml
.env.example
.gitignore
```

## Setup

```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -e .
cp .env.example .env
```

## Quick Example

```python
import asyncio
from jarvis import Event, EventBus


async def main() -> None:
    bus = EventBus()

    async def on_greeting(event: Event) -> None:
        print(f"Received {event.topic}: {event.payload}")

    bus.subscribe("greeting", on_greeting)
    await bus.publish(Event(topic="greeting", payload={"message": "Hello"}))


if __name__ == "__main__":
    asyncio.run(main())
```

## Calendar foundation

The calendar module provides timezone-aware appointments, a provider interface,
an in-memory provider for local development, conflict events, and due-reminder
events. Reminder lead times are currently limited to 24 hours.

```python
import asyncio
from datetime import datetime, timedelta, timezone

from jarvis import Appointment, CalendarService, EventBus, InMemoryCalendarProvider


async def main():
    bus = EventBus()
    calendar = CalendarService(InMemoryCalendarProvider(), bus)
    start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
    appointment = Appointment(
        id="dentist-1",
        title="Dentist",
        start=start,
        end=start + timedelta(hours=1),
    )
    await calendar.create(appointment)

asyncio.run(main())
```

`CalendarService` publishes `calendar.appointment.created`,
`calendar.appointment.updated`, `calendar.appointment.deleted`,
`calendar.conflict`, and `calendar.reminder.due` events. Google Calendar and
Outlook adapters are available as `GoogleCalendarProvider` and
`OutlookCalendarProvider`. Both accept an `AccessTokenProvider`; OAuth setup and
account consent use `OAuthTokenProvider` with `google_oauth_config` or
`microsoft_oauth_config`. The first token request opens a browser for sign-in;
refresh tokens are saved in owner-only files under `~/.config/jarvis/oauth/`.
Google requests access to events on calendars you own; Microsoft requests
calendar read/write access. Deleting through `CalendarService` requires
`confirmed=True`.

Create a Google Desktop OAuth client and a Microsoft public-client app
registration, then set the matching client IDs from `.env.example` in the
process environment. Pass the configured token provider to the calendar
adapter:

```python
import os

from jarvis import (
    GoogleCalendarProvider,
    MultiCalendarProvider,
    OAuthTokenProvider,
    google_oauth_config,
)

primary_tokens = OAuthTokenProvider(
    google_oauth_config(
        os.environ["GOOGLE_OAUTH_CLIENT_ID"],
        os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET") or None,
        expected_email=os.environ["GOOGLE_PRIMARY_ACCOUNT_EMAIL"],
    )
)
secondary_tokens = OAuthTokenProvider(
    google_oauth_config(
        os.environ["GOOGLE_OAUTH_CLIENT_ID"],
        os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET") or None,
        expected_email=os.environ["GOOGLE_SECONDARY_ACCOUNT_EMAIL"],
    )
)
google_calendar = MultiCalendarProvider(
    {
        "personal": GoogleCalendarProvider(primary_tokens),
        "secondary": GoogleCalendarProvider(secondary_tokens),
    },
    default_account="personal",
)
```

For Outlook, use `OAuthTokenProvider(microsoft_oauth_config(client_id, tenant))`
with `OutlookCalendarProvider`. The Google client secret may be required by the
OAuth client configuration. Refresh tokens are stored in plaintext with
owner-only file permissions; no OAuth credentials or account tokens belong in
the repository. Each configured Google account gets a separate token file;
its email is used as a sign-in hint and verified before the token is saved.
Calendar reads combine both accounts. New appointments default to `personal`;
set `calendar_id="secondary:primary"` to create one on the secondary account.
After installing JARVIS with `pip install -e .`, run
`jarvis-calendar-connect` to sign in and verify both Google accounts. It reads
the client ID and account emails from the process environment or local `.env`;
the client secret is optional. The `.env` file is parsed as plain key/value
data and is never executed as shell code.
