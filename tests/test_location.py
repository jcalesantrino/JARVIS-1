import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from jarvis import (
    LocationUpdate,
    LocationWebhookServer,
    SqliteLatestLocationStore,
)

TOKEN = "test-location-webhook-token-with-more-than-32-characters"


def _update(
    captured_at: datetime,
    *,
    latitude: float = 37.7749,
    longitude: float = -122.4194,
) -> LocationUpdate:
    return LocationUpdate(
        latitude=latitude,
        longitude=longitude,
        accuracy_meters=12.5,
        captured_at=captured_at,
    )


def test_location_store_retains_only_the_newest_fix(tmp_path: Path) -> None:
    store = SqliteLatestLocationStore(tmp_path / "location.sqlite3")
    now = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc)

    assert store.save(_update(now))
    assert not store.save(_update(now - timedelta(minutes=5), latitude=0))
    assert store.get_latest() == _update(now)
    assert store.save(_update(now + timedelta(minutes=5), latitude=40))
    assert store.get_latest() == _update(now + timedelta(minutes=5), latitude=40)


def test_location_update_rejects_invalid_coordinates() -> None:
    now = datetime.now(timezone.utc)
    with pytest.raises(ValueError, match="Latitude"):
        LocationUpdate(91, 0, 10, now)
    with pytest.raises(ValueError, match="Longitude"):
        LocationUpdate(0, -181, 10, now)
    with pytest.raises(ValueError, match="finite"):
        LocationUpdate(float("nan"), 0, 10, now)


def test_location_server_requires_tls_for_non_local_bind(
    tmp_path: Path,
) -> None:
    store = SqliteLatestLocationStore(tmp_path / "location.sqlite3")
    with pytest.raises(ValueError, match="requires TLS"):
        LocationWebhookServer(("0.0.0.0", 0), TOKEN, store)

    server = LocationWebhookServer(
        ("0.0.0.0", 0),
        TOKEN,
        store,
        trusted_proxy_tls=True,
    )
    server.server_close()


def test_location_webhook_requires_token_and_saves_valid_update(
    tmp_path: Path,
) -> None:
    store = SqliteLatestLocationStore(tmp_path / "location.sqlite3")
    server = LocationWebhookServer(("127.0.0.1", 0), TOKEN, store)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/api/location"
    payload = {
        "latitude": 37.7749,
        "longitude": -122.4194,
        "accuracy_meters": 12.5,
        "captured_at": datetime.now(timezone.utc).isoformat(),
    }

    try:
        web_app = Request(
            f"http://127.0.0.1:{server.server_address[1]}/",
            method="GET",
        )
        with urlopen(web_app, timeout=2) as response:
            assert response.status == 200
            assert "text/html" in response.headers["Content-Type"]
            assert b"Add to Home Screen" in response.read()

        manifest = Request(
            f"http://127.0.0.1:{server.server_address[1]}/manifest.webmanifest",
            method="GET",
        )
        with urlopen(manifest, timeout=2) as response:
            assert response.status == 200
            assert json.loads(response.read())["display"] == "standalone"

        health = Request(
            f"http://127.0.0.1:{server.server_address[1]}/health",
            method="GET",
        )
        with urlopen(health, timeout=2) as response:
            assert response.status == 200
            assert json.loads(response.read()) == {"status": "ok"}

        unauthenticated = Request(
            url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as error:
            urlopen(unauthenticated, timeout=2)
        assert error.value.code == 401

        authorized = Request(
            url,
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urlopen(authorized, timeout=2) as response:
            assert response.status == 200
            assert json.loads(response.read()) == {"stored": True}
        assert store.get_latest() is not None
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
