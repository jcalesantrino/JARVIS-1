# JARVIS iPhone location tracker

This SwiftUI source is the iPhone companion for `jarvis-location-server`.
Tracking is off until the user enables it and grants Always location access.
The webhook token is stored in the iOS Keychain. The server stores only the
most recent location fix.

The `ios/project.yml` XcodeGen specification and `.github/workflows/ios-build.yml`
let GitHub Actions compile an unsigned iOS Simulator build on a macOS runner,
so a local Mac is not required for compile checks. The simulator build cannot
be installed on a physical iPhone; that requires an appropriately signed app.

## Build and install from a PC

No local Mac is needed for compile checks. Push the repository changes to
GitHub; `.github/workflows/ios-build.yml` runs on a macOS runner, generates the
Xcode project from `ios/project.yml` with XcodeGen, and builds an unsigned
iOS Simulator app. This workflow has not run until the changes are pushed.

The simulator build cannot be installed on a physical iPhone. Device
installation requires an appropriately signed app, typically through an
Apple Developer account and TestFlight or ad hoc distribution. The current
workflow does not sign or publish the app.

Before using the iPhone app:

1. Deploy `jarvis-location-server` behind HTTPS with persistent storage.
2. Set `LOCATION_WEBHOOK_TOKEN` to a random secret of at least 32 characters
   and configure `LOCATION_STATE_PATH` on the persistent volume. Also set
   `LOCATION_PHONE_PASSWORD`; the phone sends it as the bearer credential on
   `/api/location`, and the server rejects all phone posts if it is unset.
3. Enter the HTTPS server URL, the `LOCATION_PHONE_PASSWORD` value in the
   credential field, ntfy topic, and optional ntfy token in the iPhone app.
4. Enable tracking and grant Always location and full Calendar access. The
   Google calendar must also be enabled in the iPhone's Calendar app.

iOS controls when background updates are delivered. The app uploads no more
often than every five minutes, but that is a best-effort target and can be
delayed by iOS, network availability, or battery conditions. Stopping tracking
calls `stopUpdatingLocation`; the user can also revoke permission in Settings.

The app reads current and upcoming calendar events in the next 48 hours
on-device and uses Apple MapKit to update the drive estimate as new location
fixes arrive. It sends a one-time
ntfy departure alert at the estimated leave time, with a Waze link to the
event's destination. When JARVIS is open, it can also speak the departure
alert aloud; this is enabled by default and can be turned off in the app.
When JARVIS is in the background, iOS controls whether notifications can be
spoken. You can enable Announce Notifications for ntfy in iPhone settings
(typically with supported headphones or CarPlay); JARVIS cannot guarantee
background speech through the iPhone speaker. Apple Maps and Waze may choose
different routes or ETAs.
Calendar events are read on-device. Apple Maps receives the destination for
geocoding and route calculation; ntfy receives the event title, destination,
and timing when a departure alert is sent. Location fixes are sent to the
configured JARVIS server. The Google calendar must also be enabled in the
iPhone's Calendar app for its events to appear. This first version supports
calendar events with locations, not tasks.
