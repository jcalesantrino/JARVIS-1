from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import queue
import re
import secrets
import tempfile
import threading
import time
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from ._http import JsonHttpTransport, UrlLibJsonTransport


_LOGGER = logging.getLogger(__name__)

PASTE_BACK_REDIRECT_URI = "http://localhost/"


class OAuthError(RuntimeError):
    pass


class OAuthAuthorizationPending(OAuthError):
    """Raised while waiting for the user to paste back a Google sign-in result."""


@dataclass(frozen=True)
class PasteBackAuthorization:
    """Sign-in for servers with no browser.

    The provider logs a Google link. After approving it, the browser lands on a
    page that fails to load (http://localhost/?code=...). The user copies that
    address into the setting named by ``variable_name``.
    """

    variable_name: str
    read_response: Callable[[], str]


class OAuthTokenStore(Protocol):
    async def load(self, key: str) -> dict[str, Any] | None: ...

    async def save(self, key: str, tokens: dict[str, Any]) -> None: ...


class FormHttpTransport(Protocol):
    async def post(self, url: str, form: Mapping[str, str]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class OAuthConfig:
    key: str
    client_id: str
    authorization_endpoint: str
    token_endpoint: str
    scopes: tuple[str, ...]
    client_secret: str | None = None
    authorization_parameters: tuple[tuple[str, str], ...] = ()
    expected_email: str | None = None
    userinfo_endpoint: str | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", self.key):
            raise ValueError("OAuth provider key must be alphanumeric")
        if not self.client_id.strip():
            raise ValueError("OAuth client ID cannot be empty")
        for endpoint in (self.authorization_endpoint, self.token_endpoint):
            parts = urlsplit(endpoint)
            if parts.scheme != "https" or not parts.netloc:
                raise ValueError("OAuth endpoints must use HTTPS")
        if self.userinfo_endpoint:
            parts = urlsplit(self.userinfo_endpoint)
            if parts.scheme != "https" or not parts.netloc:
                raise ValueError("OAuth user-info endpoint must use HTTPS")
        if bool(self.expected_email) != bool(self.userinfo_endpoint):
            raise ValueError(
                "Expected account email requires a user-info endpoint"
            )
        if not self.scopes:
            raise ValueError("At least one OAuth scope is required")
        reserved_parameters = {
            "client_id",
            "redirect_uri",
            "response_type",
            "scope",
            "state",
            "code_challenge",
            "code_challenge_method",
        }
        if any(
            key in reserved_parameters
            for key, _ in self.authorization_parameters
        ):
            raise ValueError(
                "OAuth authorization parameters cannot override protocol fields"
            )


class FileOAuthTokenStore:
    """Stores refresh tokens in owner-only files under the user's config directory."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or Path.home() / ".config" / "jarvis" / "oauth"

    async def load(self, key: str) -> dict[str, Any] | None:
        path = self._path(key)
        if os.name == "posix":
            try:
                await asyncio.to_thread(os.chmod, path, 0o600)
            except FileNotFoundError:
                return None
        try:
            result = await asyncio.to_thread(path.read_text, encoding="utf-8")
        except FileNotFoundError:
            return None
        tokens = json.loads(result)
        if not isinstance(tokens, dict):
            raise ValueError("Stored OAuth token data must be a JSON object")
        return tokens

    async def save(self, key: str, tokens: dict[str, Any]) -> None:
        await asyncio.to_thread(self._save_sync, key, tokens)

    def _path(self, key: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            raise ValueError("OAuth provider key must be alphanumeric")
        return self.directory / f"{key}.json"

    def _save_sync(self, key: str, tokens: dict[str, Any]) -> None:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self._path(key)
        temporary_path: str | None = None
        try:
            descriptor, temporary_path = tempfile.mkstemp(
                prefix=f".{key}-",
                suffix=".tmp",
                dir=self.directory,
            )
            if os.name == "posix":
                os.fchmod(descriptor, 0o600)
                os.chmod(self.directory, 0o700)
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                json.dump(tokens, file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary_path, path)
            temporary_path = None
            if os.name == "posix":
                os.chmod(path, 0o600)
        finally:
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except FileNotFoundError:
                    pass


class UrlLibFormHttpTransport:
    async def post(self, url: str, form: Mapping[str, str]) -> dict[str, Any]:
        return await asyncio.to_thread(self._post_sync, url, form)

    @staticmethod
    def _post_sync(url: str, form: Mapping[str, str]) -> dict[str, Any]:
        request = Request(
            url,
            data=urlencode(form).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=30) as response:
                body = response.read()
        except HTTPError as error:
            raise OAuthError(
                f"OAuth token endpoint returned HTTP {error.code}"
            ) from error
        except URLError as error:
            raise OAuthError("Could not reach the OAuth token endpoint") from error

        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise OAuthError("OAuth token endpoint returned invalid data")
        if "error" in payload:
            raise OAuthError("OAuth token exchange was rejected")
        return payload


class OAuthTokenProvider:
    def __init__(
        self,
        config: OAuthConfig,
        *,
        store: OAuthTokenStore | None = None,
        transport: FormHttpTransport | None = None,
        identity_transport: JsonHttpTransport | None = None,
        open_authorization_url: Callable[[str], bool] | None = None,
        authorization_timeout: float = 300,
        paste_back: PasteBackAuthorization | None = None,
    ) -> None:
        self.config = config
        self.paste_back = paste_back
        self.store = store or FileOAuthTokenStore()
        self.transport = transport or UrlLibFormHttpTransport()
        self.identity_transport = identity_transport or UrlLibJsonTransport()
        self.open_authorization_url = open_authorization_url or (
            lambda url: webbrowser.open(url, new=1)
        )
        if authorization_timeout <= 0:
            raise ValueError("OAuth authorization timeout must be positive")
        self.authorization_timeout = authorization_timeout
        self._lock = asyncio.Lock()

    async def get_access_token(self) -> str:
        async with self._lock:
            tokens = await self.store.load(self.config.key)
            if (
                tokens
                and self.config.expected_email
                and tokens.get("verified_email")
                != self.config.expected_email.casefold()
            ):
                tokens = None
            if tokens and self._is_access_token_valid(tokens):
                return str(tokens["access_token"])
            if tokens and tokens.get("refresh_token"):
                refreshed = await self._refresh(str(tokens["refresh_token"]))
                await self.store.save(
                    self.config.key,
                    self._merge_tokens(refreshed, tokens),
                )
                return str(refreshed["access_token"])

            if self.paste_back is not None:
                acquired = await self._authorize_paste_back(self.paste_back)
            else:
                acquired = await self._authorize()
            await self.store.save(self.config.key, acquired)
            return str(acquired["access_token"])

    def _is_access_token_valid(self, tokens: dict[str, Any]) -> bool:
        try:
            expiry = float(tokens["expires_at"])
            access_token = tokens["access_token"]
        except (KeyError, TypeError, ValueError):
            return False
        return isinstance(access_token, str) and expiry > time.time() + 60

    def _authorization_url(
        self,
        redirect_uri: str,
        state: str,
        verifier: str,
    ) -> str:
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).decode("ascii").rstrip("=")
        query = {
            "client_id": self.config.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.config.scopes),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **dict(self.config.authorization_parameters),
        }
        return f"{self.config.authorization_endpoint}?{urlencode(query)}"

    async def _authorize_paste_back(
        self,
        paste_back: PasteBackAuthorization,
    ) -> dict[str, Any]:
        pending_key = f"{self.config.key}-pending"
        pending = await self.store.load(pending_key)
        if not pending or not pending.get("state") or not pending.get("verifier"):
            pending = {
                "state": secrets.token_urlsafe(32),
                "verifier": secrets.token_urlsafe(64),
            }
            await self.store.save(pending_key, pending)
        state = str(pending["state"])
        verifier = str(pending["verifier"])

        pasted = paste_back.read_response().strip()
        code = ""
        if pasted:
            if "code=" in pasted or "error=" in pasted:
                parameters = parse_qs(urlsplit(pasted).query)
                if secrets.compare_digest(
                    parameters.get("state", [""])[0],
                    state,
                ):
                    if parameters.get("error"):
                        await self.store.save(pending_key, {})
                        raise OAuthError("Google sign-in was not approved")
                    code = parameters.get("code", [""])[0]
            else:
                code = pasted
        if code:
            form = {
                "grant_type": "authorization_code",
                "client_id": self.config.client_id,
                "code": code,
                "redirect_uri": PASTE_BACK_REDIRECT_URI,
                "code_verifier": verifier,
            }
            if self.config.client_secret:
                form["client_secret"] = self.config.client_secret
            try:
                tokens = self._normalize_tokens(
                    await self.transport.post(self.config.token_endpoint, form)
                )
                await self._verify_expected_account(tokens)
            except OAuthError:
                await self.store.save(pending_key, {})
                raise
            await self.store.save(pending_key, {})
            return tokens

        link = self._authorization_url(PASTE_BACK_REDIRECT_URI, state, verifier)
        who = self.config.expected_email or "your Google account"
        message = (
            f"Google sign-in needed for {who}. Open this link: {link} "
            f"After approving, copy the full web address of the page that "
            f"fails to load and save it as {paste_back.variable_name} "
            f"in Variables."
        )
        _LOGGER.warning(message)
        raise OAuthAuthorizationPending(message)

    async def _authorize(self) -> dict[str, Any]:
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).decode("ascii").rstrip("=")
        callback_queue: queue.Queue[dict[str, str]] = queue.Queue(maxsize=1)

        class CallbackHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parsed = urlsplit(self.path)
                if parsed.path != "/":
                    self.send_error(404)
                    return
                parameters = parse_qs(parsed.query)
                received_state = parameters.get("state", [""])[0]
                if not secrets.compare_digest(received_state, state):
                    self.send_error(400)
                    return
                error = parameters.get("error", [""])[0]
                code = parameters.get("code", [""])[0]
                if error or not code:
                    response = {"error": "Authorization was not completed"}
                else:
                    response = {"code": code}
                try:
                    callback_queue.put_nowait(response)
                except queue.Full:
                    self.send_error(409)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(
                    b"JARVIS authorization complete. You may close this window."
                )

            def log_message(self, format: str, *args: Any) -> None:
                return

        server = HTTPServer(("127.0.0.1", 0), CallbackHandler)
        redirect_uri = f"http://localhost:{server.server_port}/"
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            query = {
                "client_id": self.config.client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": " ".join(self.config.scopes),
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                **dict(self.config.authorization_parameters),
            }
            authorization_url = (
                f"{self.config.authorization_endpoint}?{urlencode(query)}"
            )
            if not self.open_authorization_url(authorization_url):
                raise OAuthError("Could not open the calendar authorization page")
            try:
                response = await asyncio.wait_for(
                    asyncio.to_thread(
                        callback_queue.get,
                        True,
                        self.authorization_timeout,
                    ),
                    timeout=self.authorization_timeout + 5,
                )
            except (asyncio.TimeoutError, queue.Empty) as error:
                raise OAuthError("Calendar authorization timed out") from error
            if "error" in response:
                raise OAuthError(response["error"])
            form = {
                "grant_type": "authorization_code",
                "client_id": self.config.client_id,
                "code": response["code"],
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            }
            if self.config.client_secret:
                form["client_secret"] = self.config.client_secret
            tokens = self._normalize_tokens(
                await self.transport.post(self.config.token_endpoint, form)
            )
            await self._verify_expected_account(tokens)
            return tokens
        finally:
            server.shutdown()
            server.server_close()
            await asyncio.to_thread(server_thread.join)

    async def _refresh(self, refresh_token: str) -> dict[str, Any]:
        form = {
            "grant_type": "refresh_token",
            "client_id": self.config.client_id,
            "refresh_token": refresh_token,
        }
        if self.config.client_secret:
            form["client_secret"] = self.config.client_secret
        tokens = await self.transport.post(self.config.token_endpoint, form)
        return self._normalize_tokens(tokens)

    @staticmethod
    def _normalize_tokens(tokens: dict[str, Any]) -> dict[str, Any]:
        try:
            access_token = tokens["access_token"]
            expires_in = int(tokens["expires_in"])
        except (KeyError, TypeError, ValueError) as error:
            raise OAuthError("OAuth response is missing token expiry data") from error
        if not isinstance(access_token, str) or not access_token or expires_in <= 0:
            raise OAuthError("OAuth response contains invalid token data")
        result: dict[str, Any] = {
            "access_token": access_token,
            "expires_at": time.time() + expires_in,
        }
        refresh_token = tokens.get("refresh_token")
        if isinstance(refresh_token, str) and refresh_token:
            result["refresh_token"] = refresh_token
        return result

    @staticmethod
    def _merge_tokens(
        updated: dict[str, Any],
        previous: dict[str, Any],
    ) -> dict[str, Any]:
        if "refresh_token" not in updated and previous.get("refresh_token"):
            updated["refresh_token"] = previous["refresh_token"]
        if "verified_email" in previous:
            updated["verified_email"] = previous["verified_email"]
        return updated

    async def _verify_expected_account(self, tokens: dict[str, Any]) -> None:
        expected_email = self.config.expected_email
        userinfo_endpoint = self.config.userinfo_endpoint
        if not expected_email or not userinfo_endpoint:
            return
        result = await self.identity_transport.request(
            "GET",
            userinfo_endpoint,
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        if (
            not result
            or not result.get("email_verified")
            or not isinstance(result.get("email"), str)
            or result["email"].casefold() != expected_email.casefold()
        ):
            raise OAuthError(
                "Authorized Google account does not match the configured account"
            )
        tokens["verified_email"] = expected_email.casefold()


def google_oauth_config(
    client_id: str,
    client_secret: str | None = None,
    expected_email: str | None = None,
) -> OAuthConfig:
    if expected_email is not None and not expected_email.strip():
        raise ValueError("Expected Google account email cannot be empty")
    key = "google"
    scopes = ["https://www.googleapis.com/auth/calendar.events.owned"]
    authorization_parameters = [
        ("access_type", "offline"),
        ("prompt", "consent"),
    ]
    userinfo_endpoint = None
    if expected_email:
        account_hash = hashlib.sha256(
            expected_email.casefold().encode("utf-8")
        ).hexdigest()[:20]
        key = f"google-{account_hash}"
        scopes.extend(("openid", "email"))
        authorization_parameters.append(("login_hint", expected_email))
        userinfo_endpoint = "https://openidconnect.googleapis.com/v1/userinfo"
    return OAuthConfig(
        key=key,
        client_id=client_id,
        client_secret=client_secret,
        authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
        token_endpoint="https://oauth2.googleapis.com/token",
        scopes=tuple(scopes),
        authorization_parameters=tuple(authorization_parameters),
        expected_email=expected_email,
        userinfo_endpoint=userinfo_endpoint,
    )


def microsoft_oauth_config(
    client_id: str,
    tenant: str = "common",
) -> OAuthConfig:
    if not re.fullmatch(r"[A-Za-z0-9.-]+", tenant):
        raise ValueError("Microsoft tenant must be a valid tenant name or ID")
    endpoint = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0"
    return OAuthConfig(
        key="microsoft",
        client_id=client_id,
        authorization_endpoint=f"{endpoint}/authorize",
        token_endpoint=f"{endpoint}/token",
        scopes=("offline_access", "https://graph.microsoft.com/Calendars.ReadWrite"),
        authorization_parameters=(("response_mode", "query"),),
    )
