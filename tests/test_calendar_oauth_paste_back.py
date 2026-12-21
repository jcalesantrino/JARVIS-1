import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from jarvis import OAuthError, OAuthTokenProvider, google_oauth_config


class MemoryTokenStore:
    def __init__(self) -> None:
        self.tokens: dict[str, Any] | None = None

    async def load(self, key: str) -> dict[str, Any] | None:
        return self.tokens

    async def save(self, key: str, tokens: dict[str, Any]) -> None:
        self.tokens = tokens


class FakeFormTransport:
    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []

    async def post(self, url: str, form: dict[str, str]) -> dict[str, Any]:
        self.calls.append(form)
        return {"access_token": "access", "expires_in": 3600, "refresh_token": "r"}


class FakeIdentityTransport:
    async def request(self, method: str, url: str, *, headers: dict[str, str], **_: Any) -> dict[str, Any]:
        return {"email": "owner@example.com", "email_verified": True}


def _provider(pending: Path, paste: str | None, store: MemoryTokenStore, transport: FakeFormTransport, open_ok: bool) -> OAuthTokenProvider:
    return OAuthTokenProvider(
        google_oauth_config("client-id", expected_email="owner@example.com"),
        store=store,
        transport=transport,
        identity_transport=FakeIdentityTransport(),
        open_authorization_url=lambda url: open_ok,
        authorization_timeout=1,
        pending_path=pending,
        paste_back_response=paste,
    )


def test_headless_run_prints_link_then_paste_back_completes(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as directory:
        pending = Path(directory) / "google-secondary.pending.json"
        store = MemoryTokenStore()
        transport = FakeFormTransport()

        # Run 1: no browser. The link is printed and state is saved; the run fails clearly.
        with pytest.raises(OAuthError, match="Sign-in link printed"):
            asyncio.run(_provider(pending, None, store, transport, False).get_access_token())
        printed = capsys.readouterr().err
        assert "accounts.google.com" in printed
        saved = json.loads(pending.read_text())
        assert saved["redirect_uri"].startswith("http://localhost:")

        # Simulate the user pasting the callback address back.
        callback = saved["redirect_uri"] + "?" + urlencode({"state": saved["state"], "code": "the-code"})

        # Run 2: paste-back completes the exchange with the same verifier and redirect URI.
        assert asyncio.run(_provider(pending, callback, store, transport, False).get_access_token()) == "access"
        form = transport.calls[0]
        assert form["code"] == "the-code"
        assert form["code_verifier"] == saved["verifier"]
        assert form["redirect_uri"] == saved["redirect_uri"]
        assert not pending.exists()


def test_paste_back_with_wrong_state_is_rejected() -> None:
    with tempfile.TemporaryDirectory() as directory:
        pending = Path(directory) / "google-secondary.pending.json"
        store = MemoryTokenStore()
        transport = FakeFormTransport()
        with pytest.raises(OAuthError):
            asyncio.run(_provider(pending, None, store, transport, False).get_access_token())
        saved = json.loads(pending.read_text())
        bad = saved["redirect_uri"] + "?" + urlencode({"state": "forged", "code": "x"})
        with pytest.raises(OAuthError, match="does not match"):
            asyncio.run(_provider(pending, bad, store, transport, False).get_access_token())
        assert transport.calls == []
        assert pending.exists()

