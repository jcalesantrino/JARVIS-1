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

## ntfy calendar reminders

Set `NTFY_TOPIC` to a topic you control (and optionally `NTFY_SERVER_URL` and
`NTFY_TOKEN`) in your environment or `.env` file. Then subscribe your phone to
the same topic using the [ntfy app](https://ntfy.sh/docs/subscribe/phone/).
On public ntfy servers, anyone who knows the topic can read or publish to it.
Use a hard-to-guess topic, enable authentication where available, and avoid
putting sensitive appointment details in notification titles.

```python
import os

from jarvis import EventBus, NtfyNotifier, attach_calendar_reminders

bus = EventBus()
notifier = NtfyNotifier(
    os.environ["NTFY_TOPIC"],
    server_url=os.environ.get("NTFY_SERVER_URL", "https://ntfy.sh"),
    token=os.environ.get("NTFY_TOKEN") or None,
    priority=os.environ.get("NTFY_PRIORITY", "default"),
)
attach_calendar_reminders(bus, notifier)
```

Whenever `CalendarService.publish_due_reminders()` publishes
`calendar.reminder.due`, JARVIS sends a push notification to that topic.

To keep calendar reminders running automatically, connect both Google
accounts once with `jarvis-calendar-connect`, set `NTFY_TOPIC` and the Google
OAuth values from `.env.example`, then install and start the worker:

```bash
pip install -e .
jarvis-reminders
```

The worker checks every `JARVIS_REMINDER_POLL_SECONDS` (300 seconds by default)
and saves its cursor and delivered reminder IDs in
`JARVIS_REMINDER_STATE_PATH`, and retries failed checks on the next poll. It
catches up for at most 24 hours after downtime and retains sent IDs across
restarts. Keep only one reminder worker running for this state database.
For Google Calendar events created by Gemini, explicit event reminder
overrides are honored; events that inherit the calendar's default reminder
use JARVIS's 15-minute default. Events with reminders explicitly disabled do
not send ntfy notifications.

## iPhone location tracking

The location receiver stores only the latest phone location, protected by
`LOCATION_WEBHOOK_TOKEN`; older delayed updates cannot replace a newer fix.
The iPhone client is in `ios/JARVISLocationTracker/`. Create a SwiftUI app in
Xcode using those source and `Info.plist` files, then enable the Location
updates background capability. The app keeps tracking off until you enable it
and grant Always location access; its token is saved in the iOS Keychain.

To run the receiver locally:

```bash
jarvis-location-server
```

Set `LOCATION_WEBHOOK_TOKEN` to a random secret of at least 32 characters and
set `LOCATION_STATE_PATH` to a persistent file. The phone posts to
`/api/location` with `Authorization: Bearer <password>`, where the password is
the value of `LOCATION_PHONE_PASSWORD`. This is a separate credential from the
web token: the phone endpoint rejects the token, and rejects every request if
`LOCATION_PHONE_PASSWORD` is unset or empty. The web tracker page keeps
signing in with `LOCATION_WEBHOOK_TOKEN` and its session cookie. For a hosted
receiver, set `LOCATION_WEBHOOK_HOST=0.0.0.0`, attach a persistent volume for the state
file, and use the platform's HTTPS URL in the iPhone app. The server refuses a
non-local bind unless TLS is configured with `LOCATION_TLS_CERTFILE` and
`LOCATION_TLS_KEYFILE`, or `LOCATION_TRUSTED_PROXY_TLS=true` explicitly
acknowledges a trusted TLS-terminating proxy. Use proxy mode only when the
provider keeps the backend port private and forces all public traffic through
HTTPS; otherwise configure TLS directly on the receiver. Keep the token
private. The app targets one update per five minutes while enabled, but iOS
may delay background location updates; exact timing is not guaranteed. The
location receiver is a separate process from `jarvis-reminders`.
On iPhone, the companion also reads upcoming calendar events locally, uses
Apple MapKit to estimate the drive, and sends a one-time ntfy departure alert
with a Waze navigation link. The ETA may differ from Waze's own route estimate.
This initial drive-alert flow supports calendar events with locations; JARVIS
does not yet have a task model with destinations.

### iPhone voice assistant and Gemini

The iPhone app provides an in-app voice button for spoken commands and
questions. Say "start tracking" or "stop tracking" to control location
tracking; other speech is sent to Gemini for a reply. This microphone-based
recognition works only while JARVIS is open and listening. Siri Shortcuts also
provide "Start tracking with JARVIS" and "Stop tracking with JARVIS" commands.

Set `GEMINI_API_KEY` on the JARVIS server (and optionally `GEMINI_MODEL`) to
enable chat. The key stays on the server; do not put it in the iPhone app or
repository. Chat requests use the authenticated `/api/chat` endpoint and the
same private `LOCATION_WEBHOOK_TOKEN`. Recent conversation turns are kept in
the app's memory and sent to Gemini for context; JARVIS does not persist chat
history. Speech recognition and spoken replies run on the iPhone. Gemini
receives the chat text, not the microphone audio or location. Gemini API usage
may have separate usage limits or charges; check Google's current terms for
your account.

### iPhone web app

The location server also serves a home-screen web app at its root URL. Open the
server's HTTPS address in iPhone Safari, tap **Share → Add to Home Screen**,
then open JARVIS and enter the private location token to start tracking. The
page sends location updates about every five minutes while it remains open and
active; iOS may pause it when you switch apps or lock the screen. The token is
kept in the page only. This browser version does not read the iPhone calendar
or calculate drive ETAs.

#### Deploy the location web app on Railway

1. In Railway, create a project from the `jcalesantrino/JARVIS-1` GitHub
   repository and deploy the `main` branch.
2. Set the build command to `pip install .` and the start command to
   `jarvis-location-server`.
3. Add a persistent volume mounted at `/data`.
4. Configure these service variables:

   ```text
   LOCATION_WEBHOOK_TOKEN=<random private value of at least 32 characters>
   LOCATION_PHONE_PASSWORD=<private password the phone sends to /api/location>
   LOCATION_WEBHOOK_HOST=0.0.0.0
   LOCATION_STATE_PATH=/data/location.sqlite3
   LOCATION_TRUSTED_PROXY_TLS=true
   GEMINI_API_KEY=<private Gemini API key>
   GEMINI_MODEL=gemini-2.5-flash
   ```

   Set the Gemini variables only if you want to enable chat. Keep the API key
   in Railway's service variables; never add it to the repository or iPhone app.
   Use `LOCATION_TRUSTED_PROXY_TLS=true` only if Railway keeps the service port
   private and routes all public traffic through its HTTPS proxy. Otherwise,
   configure `LOCATION_TLS_CERTFILE` and `LOCATION_TLS_KEYFILE` for TLS on the
   server itself. Never expose the backend HTTP port directly.
5. Generate a public HTTPS domain and confirm `https://<domain>/health` returns
   `{"status":"ok"}`. The web app is served at `https://<domain>/`.
6. On iPhone, open that HTTPS address in Safari and use **Share → Add to Home
   Screen**. Enter the same private token in the page to start foreground-only
   location tracking.

Do not put the location token in GitHub files or send it in chat. The webpage
only updates location while open and active; iOS can pause it in the background.

To start it automatically on Linux with systemd, create
`~/.config/systemd/user/jarvis-reminders.service`:

```ini
[Unit]
Description=JARVIS calendar reminders

[Service]
Type=simple
WorkingDirectory=%h/JARVIS-1
ExecStart=%h/JARVIS-1/.venv/bin/jarvis-reminders
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
```

Then enable it with:

```bash
systemctl --user daemon-reload
systemctl --user enable --now jarvis-reminders
```

Adjust the project paths if JARVIS is installed elsewhere. Check worker logs
with `journalctl --user -u jarvis-reminders`.

The worker is not tied to systemd: a hosted worker service can run the
`jarvis-reminders` command after installing the project. For Railway, configure
the Google OAuth and ntfy values as service variables, attach a persistent
volume (for example at `/data`), and set
`JARVIS_REMINDER_STATE_PATH=/data/reminders.sqlite3` and
`JARVIS_OAUTH_TOKEN_DIR=/data/oauth`. Run one worker replica so its SQLite
state is not concurrently accessed by multiple schedulers. Without a persistent
volume, both reminder deduplication state and OAuth tokens are lost on
redeploy; a future multi-replica deployment should move this state to a shared
database.
