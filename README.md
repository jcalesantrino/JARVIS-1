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
account consent are separate and have not been configured yet.
