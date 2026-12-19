import asyncio
import os
import stat
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen

from jarvis import (
    FileOAuthTokenStore,
    OAuthTokenProvider,
    google_oauth_config,
    microsoft_oauth_config,
)


class MemoryTokenStore:
    def __init__(self, tokens: dict[str, Any] | None = None) -> None:
        self.tokens = tokens

    async def load(self, key: str) -> dict[str, Any] | None:
        return self.tokens

    async def save(self, key: str, tokens: dict[str, Any]) -> None:
        self.tokens = tokens


class FakeFormTransport:
    def __init__(self, *responses: dict[str, Any]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, str]]] = []

    async def post(self, url: str, form: dict[str, str]) -> dict[str, Any]:
        self.calls.append((url, form))
        return self.responses.pop(0)


def test_oauth_provider_refreshes_access_token() -> None:
    async def run() -> None:
        store = MemoryTokenStore(
            {"access_token": "expired", "expires_at": 0, "refresh_token": "refresh"}
        )
        transport = FakeFormTransport(
            {"access_token": "fresh", "expires_in": 3600}
        )
        provider = OAuthTokenProvider(
            google_oauth_config("client-id", "client-secret"),
            store=store,
            transport=transport,
        )

        assert await provider.get_access_token() == "fresh"
        assert transport.calls[0][1] == {
            "grant_type": "refresh_token",
            "client_id": "client-id",
            "refresh_token": "refresh",
            "client_secret": "client-secret",
        }
        assert store.tokens["refresh_token"] == "refresh"

    asyncio.run(run())


def test_oauth_provider_uses_pkce_authorization_flow() -> None:
    async def run() -> None:
        store = MemoryTokenStore()
        transport = FakeFormTransport(
            {
                "access_token": "access",
                "expires_in": 3600,
                "refresh_token": "refresh",
            }
        )
        authorization_parameters: dict[str, list[str]] = {}

        def open_authorization_url(url: str) -> bool:
            nonlocal authorization_parameters
            authorization_parameters = parse_qs(urlsplit(url).query)
            assert authorization_parameters["code_challenge_method"] == ["S256"]
            redirect_uri = authorization_parameters["redirect_uri"][0]
            callback_url = (
                f"{redirect_uri}?"
                + urlencode(
                    {
                        "state": authorization_parameters["state"][0],
                        "code": "authorization-code",
                    }
                )
            )
            with urlopen(callback_url, timeout=3) as response:
                assert response.status == 200
            return True

        provider = OAuthTokenProvider(
            google_oauth_config("client-id"),
            store=store,
            transport=transport,
            open_authorization_url=open_authorization_url,
            authorization_timeout=3,
        )

        assert await provider.get_access_token() == "access"
        token_url, form = transport.calls[0]
        assert token_url == "https://oauth2.googleapis.com/token"
        assert form["grant_type"] == "authorization_code"
        assert form["code"] == "authorization-code"
        assert len(form["code_verifier"]) >= 43
        assert authorization_parameters["scope"] == [
            "https://www.googleapis.com/auth/calendar.events.owned"
        ]
        assert store.tokens["refresh_token"] == "refresh"

    asyncio.run(run())


def test_oauth_file_store_restricts_token_file_permissions() -> None:
    async def run() -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = FileOAuthTokenStore(Path(directory) / "oauth")
            tokens = {
                "access_token": "access",
                "refresh_token": "refresh",
                "expires_at": 123.0,
            }

            await store.save("google", tokens)
            loaded = await store.load("google")

            assert loaded == tokens
            if os.name == "posix":
                file_path = Path(directory) / "oauth" / "google.json"
                config_directory = Path(directory) / "oauth"
                file_mode = stat.S_IMODE(file_path.stat().st_mode)
                directory_mode = stat.S_IMODE(config_directory.stat().st_mode)
                assert file_mode == 0o600
                assert directory_mode == 0o700

    asyncio.run(run())


def test_microsoft_oauth_requests_calendar_read_write_scope() -> None:
    config = microsoft_oauth_config("client-id")

    assert config.scopes == (
        "offline_access",
        "https://graph.microsoft.com/Calendars.ReadWrite",
    )
    assert config.authorization_endpoint.startswith(
        "https://login.microsoftonline.com/common/"
    )
