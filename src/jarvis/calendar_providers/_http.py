from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen


JsonObject = dict[str, Any]


class AccessTokenProvider(Protocol):
    async def get_access_token(self) -> str: ...


class JsonHttpTransport(Protocol):
    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        params: Mapping[str, str] | None = None,
        json_body: JsonObject | None = None,
    ) -> JsonObject | None: ...


class CalendarApiError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"Calendar API returned HTTP {status}: {message}")
        self.status = status


class UrlLibJsonTransport:
    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        params: Mapping[str, str] | None = None,
        json_body: JsonObject | None = None,
    ) -> JsonObject | None:
        return await asyncio.to_thread(
            self._request_sync,
            method,
            url,
            headers,
            params,
            json_body,
        )

    @staticmethod
    def _request_sync(
        method: str,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, str] | None,
        json_body: JsonObject | None,
    ) -> JsonObject | None:
        if params:
            parts = urlsplit(url)
            query = "&".join(
                item for item in (parts.query, urlencode(params)) if item
            )
            url = urlunsplit(
                (parts.scheme, parts.netloc, parts.path, query, parts.fragment)
            )

        request_headers = dict(headers)
        body = None
        if json_body is not None:
            request_headers["Content-Type"] = "application/json"
            body = json.dumps(json_body).encode("utf-8")
        request = Request(
            url,
            data=body,
            headers=request_headers,
            method=method,
        )

        try:
            with urlopen(request, timeout=30) as response:
                response_body = response.read()
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise CalendarApiError(error.code, detail) from error
        except URLError as error:
            raise RuntimeError(
                f"Calendar API request failed: {error.reason}"
            ) from error

        if not response_body:
            return None
        parsed = json.loads(response_body)
        if not isinstance(parsed, dict):
            raise ValueError("Calendar API returned a non-object JSON response")
        return parsed
