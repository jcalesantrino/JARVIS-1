import asyncio
from io import StringIO
from pathlib import Path
import tempfile

from jarvis.calendar_cli import _connect_google_accounts, _read_environment_file
from jarvis.calendar_providers.oauth import OAuthConfig


class FakeTokenProvider:
    def __init__(self, config: OAuthConfig, authorized: list[str]) -> None:
        self.config = config
        self.authorized = authorized

    async def get_access_token(self) -> str:
        self.authorized.append(str(self.config.expected_email))
        return "test-access-token"


def test_calendar_cli_reads_env_file_as_data() -> None:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / ".env"
        path.write_text(
            "GOOGLE_OAUTH_CLIENT_ID=client-id\n"
            "GOOGLE_OAUTH_CLIENT_SECRET='secret=value'\n"
            "# ignored comment\n",
            encoding="utf-8",
        )

        assert _read_environment_file(path) == {
            "GOOGLE_OAUTH_CLIENT_ID": "client-id",
            "GOOGLE_OAUTH_CLIENT_SECRET": "secret=value",
        }


def test_calendar_cli_connects_both_google_accounts() -> None:
    async def run() -> None:
        authorized: list[str] = []
        configs: list[OAuthConfig] = []
        output = StringIO()
        values = {
            "GOOGLE_OAUTH_CLIENT_ID": "client-id",
            "GOOGLE_OAUTH_CLIENT_SECRET": "client-secret",
            "GOOGLE_PRIMARY_ACCOUNT_EMAIL": "personal@example.com",
            "GOOGLE_SECONDARY_ACCOUNT_EMAIL": "secondary@example.com",
        }

        def factory(config: OAuthConfig) -> FakeTokenProvider:
            configs.append(config)
            return FakeTokenProvider(config, authorized)

        await _connect_google_accounts(
            values,
            token_provider_factory=factory,
            output=output,
        )

        assert authorized == [
            "personal@example.com",
            "secondary@example.com",
        ]
        assert configs[0].key != configs[1].key
        assert "Connected and verified personal account" in output.getvalue()
        assert "Connected and verified secondary account" in output.getvalue()

    asyncio.run(run())
