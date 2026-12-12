"""Typed startup configuration tests."""

from pathlib import Path
from typing import cast

import pytest

from squid.config import (
    load_api_process_config,
    load_application_config,
    load_bot_process_config,
)
from squid.core.errors import ConfigurationError

BASE_ENVIRONMENT = {
    "SQUID_DATABASE_URL": "postgresql://user:password@database.example/squid",
    "SQUID_VERIFICATION_CODE_PEPPER": "verification-pepper",
    "SQUID_API_KEY_PEPPER": "api-key-pepper-for-tests",
    "SQUID_API_SESSION_PEPPER": "session-pepper-for-tests",
    "SQUID_API_IDEMPOTENCY_ACTIVE_KEY_ID": "test-v1",
    "SQUID_API_IDEMPOTENCY_KEYS": '{"test-v1":"MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="}',
}


def _issues(error: ConfigurationError) -> list[dict[str, str]]:
    return cast(list[dict[str, str]], error.context["issues"])


@pytest.fixture
def dotenv(tmp_path: Path) -> Path:
    """Return a temporary dotenv path, absent until a test writes it.

    Loaders given this path cannot pick up the checkout's .env file.
    """
    return tmp_path / ".env"


def _set_environment(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    for name, value in {**BASE_ENVIRONMENT, **values}.items():
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize(
    "settings",
    [
        {"SQUID_MINECRAFT_AUTH_PEPPER": "minecraft-auth-pepper-with-32-bytes"},
        {"SQUID_MINECRAFT_AUTH_VERIFICATION_URI": "https://catalogue.example/minecraft/link"},
        {
            "SQUID_MINECRAFT_AUTH_PEPPER": "minecraft-auth-pepper-with-32-bytes",
            "SQUID_MINECRAFT_AUTH_VERIFICATION_URI": "http://catalogue.example/minecraft/link",
        },
    ],
)
def test_minecraft_auth_requires_a_complete_https_device_flow(
    monkeypatch: pytest.MonkeyPatch,
    settings: dict[str, str],
    dotenv: Path,
) -> None:
    _set_environment(monkeypatch, SQUID_API_SECRET="api-secret", **settings)

    with pytest.raises(ConfigurationError) as exc_info:
        load_api_process_config(dotenv_path=dotenv)

    assert any(issue["field"] == "minecraft_auth" for issue in _issues(exc_info.value))


def test_enabled_schematic_rendering_requires_a_pack(monkeypatch: pytest.MonkeyPatch, dotenv: Path) -> None:
    _set_environment(monkeypatch, SQUID_DISCORD_TOKEN="discord-token", SQUID_SCHEMATIC_RENDER_ENABLED="true")

    with pytest.raises(ConfigurationError) as exc_info:
        load_bot_process_config(dotenv_path=dotenv)

    assert any(issue["field"] == "schematic" for issue in _issues(exc_info.value))


def test_process_loaders_require_only_their_own_transport(monkeypatch: pytest.MonkeyPatch, dotenv: Path) -> None:
    _set_environment(monkeypatch, SQUID_DISCORD_TOKEN="discord-token")
    assert load_bot_process_config(dotenv_path=dotenv).discord.token.get_secret_value() == "discord-token"

    monkeypatch.delenv("SQUID_DISCORD_TOKEN")
    monkeypatch.setenv("SQUID_API_SECRET", "api-secret")
    assert load_api_process_config(dotenv_path=dotenv).api.secret.get_secret_value() == "api-secret"


def test_api_key_pepper_requires_enough_entropy_material(monkeypatch: pytest.MonkeyPatch, dotenv: Path) -> None:
    _set_environment(monkeypatch, SQUID_API_SECRET="api-secret-long-enough", SQUID_API_KEY_PEPPER="too-short")

    with pytest.raises(ConfigurationError) as exc_info:
        load_api_process_config(dotenv_path=dotenv)

    assert any(issue["field"] == "api.key_pepper" for issue in _issues(exc_info.value))


@pytest.mark.parametrize(
    ("active_key_id", "keys", "field"),
    [
        ("missing", '{"current":"MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="}', "api"),
        ("current", '{"current":"dG9vLXNob3J0"}', "api.idempotency_keys"),
        ("bad key id", '{"bad key id":"MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="}', "api.idempotency_keys"),
    ],
)
def test_idempotency_encryption_keyring_is_complete_and_strong(
    monkeypatch: pytest.MonkeyPatch,
    active_key_id: str,
    keys: str,
    field: str,
    dotenv: Path,
) -> None:
    """Report keyring failures against the settings an operator can change.

    Individual key errors belong to api.idempotency_keys. Checking that the active
    key exists spans two settings, so that error belongs to the api group.
    """
    _set_environment(
        monkeypatch,
        SQUID_API_SECRET="api-secret-long-enough",
        SQUID_API_IDEMPOTENCY_ACTIVE_KEY_ID=active_key_id,
        SQUID_API_IDEMPOTENCY_KEYS=keys,
    )

    with pytest.raises(ConfigurationError) as exc_info:
        load_api_process_config(dotenv_path=dotenv)

    assert any(issue["field"] == field for issue in _issues(exc_info.value))


def test_configuration_errors_do_not_expose_inputs(monkeypatch: pytest.MonkeyPatch, dotenv: Path) -> None:
    secret_value = "postgresql://user:super-secret-password@database.example/squid"
    _set_environment(
        monkeypatch,
        SQUID_DATABASE_URL=secret_value,
        SQUID_DISCORD_TOKEN="discord-token",
        SQUID_API_SECRET="api-secret",
        SQUID_API_PORT="not-a-port",
        SQUID_LOG_LEVEL="very-loud",
    )

    with pytest.raises(ConfigurationError) as exc_info:
        load_application_config(dotenv_path=dotenv)

    rendered_error = f"{exc_info.value} {exc_info.value.backend_detail()} {exc_info.value.context}"
    assert "super-secret-password" not in rendered_error
    assert "not-a-port" not in rendered_error
    assert "very-loud" not in rendered_error
