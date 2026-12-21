from __future__ import annotations

import logging
import sqlite3
import ssl
import sys
from pathlib import Path

from .ai import GeminiClient
from .calendar_cli import _environment
from .location import LocationWebhookServer, SqliteLatestLocationStore

_LOGGER = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    values = _environment()
    token = values.get("LOCATION_WEBHOOK_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "Could not start JARVIS location receiver: "
            "set LOCATION_WEBHOOK_TOKEN"
        )

    phone_password = values.get("LOCATION_PHONE_PASSWORD", "").strip()
    if not phone_password:
        _LOGGER.warning(
            "LOCATION_PHONE_PASSWORD is not set; phone location posts will be "
            "rejected"
        )

    try:
        port = int(values.get("PORT") or values.get("LOCATION_WEBHOOK_PORT", "8080"))
        if not 1 <= port <= 65535:
            raise ValueError("Port must be between 1 and 65535")
        host = values.get("LOCATION_WEBHOOK_HOST", "127.0.0.1")
        certfile = values.get("LOCATION_TLS_CERTFILE", "").strip()
        keyfile = values.get("LOCATION_TLS_KEYFILE", "").strip()
        if bool(certfile) != bool(keyfile):
            raise ValueError(
                "Set both LOCATION_TLS_CERTFILE and LOCATION_TLS_KEYFILE for TLS"
            )
        tls_context = None
        if certfile:
            tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls_context.minimum_version = ssl.TLSVersion.TLSv1_2
            tls_context.load_cert_chain(certfile, keyfile)
        trusted_proxy_value = values.get(
            "LOCATION_TRUSTED_PROXY_TLS", "false"
        ).strip().lower()
        if trusted_proxy_value not in {"true", "false"}:
            raise ValueError("LOCATION_TRUSTED_PROXY_TLS must be true or false")
        state_path = Path(
            values.get(
                "LOCATION_STATE_PATH",
                "~/.local/state/jarvis/location.sqlite3",
            )
        ).expanduser()
        store = SqliteLatestLocationStore(state_path)
        gemini_api_key = values.get("GEMINI_API_KEY", "").strip()
        gemini_model = values.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
        server = LocationWebhookServer(
            (host, port),
            token,
            store,
            tls_context=tls_context,
            trusted_proxy_tls=trusted_proxy_value == "true",
            phone_password=phone_password,
            chat_provider=(
                GeminiClient(gemini_api_key, model=gemini_model)
                if gemini_api_key
                else None
            ),
        )
    except (OSError, sqlite3.Error, ValueError) as error:
        raise SystemExit(f"Could not start JARVIS location receiver: {error}") from error

    _LOGGER.info("Starting JARVIS location receiver on %s:%s", *server.server_address)
    with server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            _LOGGER.info("Stopping JARVIS location receiver")


if __name__ == "__main__":
    main()
