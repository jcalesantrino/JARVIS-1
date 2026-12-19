from __future__ import annotations

import asyncio
import os
import re
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TextIO

from .calendar_providers import AccessTokenProvider
from .calendar_providers.oauth import (
    OAuthConfig,
    OAuthError,
    OAuthTokenProvider,
    google_oauth_config,
)


def _read_environment_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        1,
    ):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key.strip()):
            raise ValueError(f"Invalid environment entry at {path}:{line_number}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _environment(path: Path = Path(".env")) -> dict[str, str]:
    values = _read_environment_file(path)
    values.update({key: value for key, value in os.environ.items() if value})
    return values


async def _connect_google_accounts(
    values: Mapping[str, str],
    *,
    token_provider_factory: Callable[
        [OAuthConfig],
        AccessTokenProvider,
    ] = OAuthTokenProvider,
    output: TextIO = sys.stdout,
) -> None:
    required = (
        "GOOGLE_OAUTH_CLIENT_ID",
        "GOOGLE_PRIMARY_ACCOUNT_EMAIL",
        "GOOGLE_SECONDARY_ACCOUNT_EMAIL",
    )
    missing = [key for key in required if not values.get(key, "").strip()]
    if missing:
        raise ValueError(
            "Set these values in .env before connecting: " + ", ".join(missing)
        )

    client_id = values["GOOGLE_OAUTH_CLIENT_ID"].strip()
    client_secret = values.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip() or None
    accounts = (
        ("personal", values["GOOGLE_PRIMARY_ACCOUNT_EMAIL"].strip()),
        ("secondary", values["GOOGLE_SECONDARY_ACCOUNT_EMAIL"].strip()),
    )
    if accounts[0][1].casefold() == accounts[1][1].casefold():
        raise ValueError("Primary and secondary Google account emails must differ")

    for label, email in accounts:
        provider = token_provider_factory(
            google_oauth_config(
                client_id,
                client_secret,
                expected_email=email,
            )
        )
        await provider.get_access_token()
        print(f"Connected and verified {label} account: {email}", file=output)


def main() -> None:
    try:
        asyncio.run(_connect_google_accounts(_environment()))
    except (OAuthError, ValueError) as error:
        raise SystemExit(f"Google calendar setup failed: {error}") from error


if __name__ == "__main__":
    main()
