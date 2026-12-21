from __future__ import annotations

import hmac
import importlib.resources
import ipaddress
import json
import logging
import math
import os
import sqlite3
import ssl
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator, Protocol
from urllib.parse import urlsplit

from .ai import ChatMessage, ChatProvider, GeminiApiError

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class LocationUpdate:
    latitude: float
    longitude: float
    accuracy_meters: float
    captured_at: datetime

    def __post_init__(self) -> None:
        coordinates = (self.latitude, self.longitude, self.accuracy_meters)
        if not all(math.isfinite(value) for value in coordinates):
            raise ValueError("Location coordinates and accuracy must be finite")
        if not -90 <= self.latitude <= 90:
            raise ValueError("Latitude must be between -90 and 90")
        if not -180 <= self.longitude <= 180:
            raise ValueError("Longitude must be between -180 and 180")
        if self.accuracy_meters < 0:
            raise ValueError("Location accuracy cannot be negative")
        if self.captured_at.tzinfo is None or self.captured_at.utcoffset() is None:
            raise ValueError("Location timestamp must include a timezone")

    @classmethod
    def from_payload(cls, payload: object) -> LocationUpdate:
        if not isinstance(payload, dict):
            raise ValueError("Location request must be a JSON object")
        numbers: dict[str, float] = {}
        for field in ("latitude", "longitude", "accuracy_meters"):
            value = payload.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{field} must be a number")
            numbers[field] = float(value)

        captured_at = payload.get("captured_at")
        if not isinstance(captured_at, str):
            raise ValueError("captured_at must be an ISO 8601 timestamp")
        try:
            timestamp = datetime.fromisoformat(
                captured_at.replace("Z", "+00:00")
            )
        except ValueError as error:
            raise ValueError(
                "captured_at must be an ISO 8601 timestamp"
            ) from error
        return cls(
            latitude=numbers["latitude"],
            longitude=numbers["longitude"],
            accuracy_meters=numbers["accuracy_meters"],
            captured_at=timestamp,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "latitude": self.latitude,
            "longitude": self.longitude,
            "accuracy_meters": self.accuracy_meters,
            "captured_at": self.captured_at.isoformat(),
        }


class LatestLocationStore(Protocol):
    def save(self, update: LocationUpdate) -> bool: ...

    def get_latest(self) -> LocationUpdate | None: ...


class SqliteLatestLocationStore:
    def __init__(self, path: Path | str | None = None) -> None:
        if path is None:
            path = Path.home() / ".local/state/jarvis/location.sqlite3"
        elif not str(path).strip():
            raise ValueError("Location state path cannot be empty")
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._initialize()

    def save(self, update: LocationUpdate) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO latest_location "
                "(id, latitude, longitude, accuracy_meters, captured_at) "
                "VALUES (1, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "latitude = excluded.latitude, "
                "longitude = excluded.longitude, "
                "accuracy_meters = excluded.accuracy_meters, "
                "captured_at = excluded.captured_at "
                "WHERE julianday(excluded.captured_at) >= "
                "julianday(latest_location.captured_at)",
                (
                    update.latitude,
                    update.longitude,
                    update.accuracy_meters,
                    update.captured_at.isoformat(),
                ),
            )
        return cursor.rowcount > 0

    def get_latest(self) -> LocationUpdate | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT latitude, longitude, accuracy_meters, captured_at "
                "FROM latest_location WHERE id = 1"
            ).fetchone()
        if row is None:
            return None
        return LocationUpdate(
            latitude=row[0],
            longitude=row[1],
            accuracy_meters=row[2],
            captured_at=datetime.fromisoformat(row[3]),
        )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30)
        try:
            connection.execute("PRAGMA busy_timeout = 30000")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS latest_location ("
                "id INTEGER PRIMARY KEY CHECK (id = 1), "
                "latitude REAL NOT NULL, "
                "longitude REAL NOT NULL, "
                "accuracy_meters REAL NOT NULL, "
                "captured_at TEXT NOT NULL)"
            )
        if os.name == "posix":
            os.chmod(self.path, 0o600)


class LocationWebhookServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        token: str,
        store: LatestLocationStore,
        *,
        tls_context: ssl.SSLContext | None = None,
        trusted_proxy_tls: bool = False,
        chat_provider: ChatProvider | None = None,
        phone_password: str | None = None,
    ) -> None:
        if len(token.strip()) < 32:
            raise ValueError("LOCATION_WEBHOOK_TOKEN must be at least 32 characters")
        if (
            not _is_loopback_host(address[0])
            and tls_context is None
            and not trusted_proxy_tls
        ):
            raise ValueError(
                "A non-local location server requires TLS or an explicitly "
                "trusted TLS-terminating proxy"
            )
        self.token = token.strip()
        self.secure_cookies = tls_context is not None or trusted_proxy_tls
        self.session_value = hmac.new(
            self.token.encode(), b"jarvis-session", "sha256"
        ).hexdigest()
        # The phone authenticates to /api/location with this password instead
        # of the web token. An unset or empty value rejects every phone request.
        self.phone_password = (phone_password or "").strip()
        self.store = store
        self.chat_provider = chat_provider
        super().__init__(address, _LocationRequestHandler)
        if tls_context is not None:
            self.socket = tls_context.wrap_socket(self.socket, server_side=True)


class _LocationRequestHandler(BaseHTTPRequestHandler):
    server: LocationWebhookServer

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/health":
            self._respond(200, {"status": "ok"})
            return
        if path == "/api/session":
            self._respond(200, {"signed_in": self._authorized()})
            return
        assets = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/app.css": ("app.css", "text/css; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/manifest.webmanifest": (
                "manifest.webmanifest",
                "application/manifest+json",
            ),
            "/service-worker.js": (
                "service-worker.js",
                "text/javascript; charset=utf-8",
            ),
            "/icon.svg": ("icon.svg", "image/svg+xml"),
        }
        asset = assets.get(path)
        if asset is not None:
            self._serve_asset(*asset)
            return
        self._respond(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path == "/api/session":
            if not self._bearer_authorized():
                self._respond(401, {"error": "Unauthorized"})
                return
            self._respond(
                200,
                {"signed_in": True},
                cookie=self._session_cookie(self.server.session_value, _SESSION_SECONDS),
            )
            return
        if self.path == "/api/logout":
            self._respond(200, {"signed_in": False}, cookie=self._session_cookie("", 0))
            return
        if self.path == "/api/chat":
            self._handle_chat()
            return
        if self.path != "/api/location":
            self._respond(404, {"error": "Not found"})
            return
        if not (self._phone_authorized() or self._cookie_authorized()):
            self._respond(401, {"error": "Unauthorized"})
            return
        if self.headers.get_content_type() != "application/json":
            self._respond(415, {"error": "Content-Type must be application/json"})
            return

        content_length = self.headers.get("Content-Length")
        if content_length is None:
            self._respond(411, {"error": "Content-Length is required"})
            return
        try:
            length = int(content_length)
        except ValueError:
            self._respond(400, {"error": "Invalid Content-Length"})
            return
        if length < 1 or length > 8192:
            self._respond(413, {"error": "Request body must be under 8 KB"})
            return

        try:
            payload = json.loads(self.rfile.read(length))
            update = LocationUpdate.from_payload(payload)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            self._respond(400, {"error": str(error)})
            return

        try:
            stored = self.server.store.save(update)
        except sqlite3.Error:
            _LOGGER.exception("Could not store location update")
            self._respond(500, {"error": "Could not store location update"})
            return
        self._respond(200, {"stored": stored})

    def _handle_chat(self) -> None:
        if not self._authorized():
            self._respond(401, {"error": "Unauthorized"})
            return
        if self.headers.get_content_type() != "application/json":
            self._respond(415, {"error": "Content-Type must be application/json"})
            return

        content_length = self.headers.get("Content-Length")
        if content_length is None:
            self._respond(411, {"error": "Content-Length is required"})
            return
        try:
            length = int(content_length)
        except ValueError:
            self._respond(400, {"error": "Invalid Content-Length"})
            return
        if length < 1 or length > 8192:
            self._respond(413, {"error": "Request body must be under 8 KB"})
            return

        try:
            payload = json.loads(self.rfile.read(length))
            messages = _chat_messages_from_payload(payload)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            self._respond(400, {"error": str(error)})
            return

        if self.server.chat_provider is None:
            self._respond(503, {"error": "Gemini chat is not configured"})
            return
        try:
            answer = self.server.chat_provider.reply(messages)
        except GeminiApiError:
            _LOGGER.exception("Gemini chat request failed")
            self._respond(502, {"error": "Gemini could not answer right now"})
            return
        self._respond(200, {"text": answer})

    def log_message(self, format: str, *args: object) -> None:
        return

    def _authorized(self) -> bool:
        return self._bearer_authorized() or self._cookie_authorized()

    def _bearer_authorized(self) -> bool:
        provided = self.headers.get("Authorization", "")
        expected = f"Bearer {self.server.token}"
        return hmac.compare_digest(provided.encode(), expected.encode())

    def _phone_authorized(self) -> bool:
        password = self.server.phone_password
        if not password:
            return False
        provided = self.headers.get("Authorization", "")
        expected = f"Bearer {password}"
        return hmac.compare_digest(provided.encode(), expected.encode())

    def _cookie_authorized(self) -> bool:
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except CookieError:
            return False
        morsel = jar.get(_SESSION_COOKIE)
        if morsel is None:
            return False
        return hmac.compare_digest(
            morsel.value.encode(), self.server.session_value.encode()
        )

    def _session_cookie(self, value: str, max_age: int) -> str:
        parts = [
            f"{_SESSION_COOKIE}={value}",
            "Path=/",
            f"Max-Age={max_age}",
            "HttpOnly",
            "SameSite=Strict",
        ]
        if self.server.secure_cookies:
            parts.append("Secure")
        return "; ".join(parts)

    def _respond(
        self,
        status: int,
        payload: dict[str, object],
        *,
        cookie: str | None = None,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _serve_asset(self, filename: str, content_type: str) -> None:
        try:
            body = importlib.resources.files("jarvis.web").joinpath(
                filename
            ).read_bytes()
        except OSError:
            _LOGGER.exception("Could not read JARVIS web app asset %s", filename)
            self._respond(500, {"error": "Could not load JARVIS web app"})
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "geolocation=(self)")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)


_SESSION_COOKIE = "jarvis_session"
_SESSION_SECONDS = 365 * 24 * 60 * 60


def _is_loopback_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _chat_messages_from_payload(payload: object) -> list[ChatMessage]:
    if not isinstance(payload, dict):
        raise ValueError("Chat request must be a JSON object")
    raw_messages = payload.get("messages")
    if not isinstance(raw_messages, list) or not 1 <= len(raw_messages) <= 16:
        raise ValueError("Chat request must contain 1 to 16 messages")

    messages: list[ChatMessage] = []
    previous_role: str | None = None
    total_characters = 0
    for raw_message in raw_messages:
        if not isinstance(raw_message, dict):
            raise ValueError("Each chat message must be an object")
        role = raw_message.get("role")
        text = raw_message.get("text")
        if role not in {"user", "model"}:
            raise ValueError("Chat message role must be user or model")
        if role == previous_role:
            raise ValueError("Chat messages must alternate between user and model")
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise ValueError("Chat message text must contain 1 to 2000 characters")
        total_characters += len(text)
        if total_characters > 7000:
            raise ValueError("Chat history must contain at most 7000 characters")
        messages.append({"role": role, "text": text.strip()})
        previous_role = role
    if messages[0]["role"] != "user" or messages[-1]["role"] != "user":
        raise ValueError("Chat history must start and end with a user message")
    return messages
