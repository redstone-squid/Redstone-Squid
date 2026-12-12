"""Typed startup configuration tests."""

from functools import partial
from pathlib import Path
from typing import cast

import pytest

from squid.config import (
    EMBEDDING_DIMENSION,
    ApplicationConfig,
    ObjectStorageConfig,
    UpstreamHttpConfig,
    load_api_process_config,
    load_application_config,
    load_bot_process_config,
    load_or_exit,
)
from squid.core.errors import ConfigurationError
from squid.core.media.application.jobs import MEDIA_ARTIFACT_PUBLICATION_LEASE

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


def test_media_publication_lease_exceeds_the_configured_s3_retry_envelope() -> None:
    storage = ObjectStorageConfig(
        connect_timeout_seconds=60,
        read_timeout_seconds=3600,
        max_attempts=10,
    )
    conservative_attempts = storage.max_attempts + 1
    maximum_published_objects = 3
    configured_io_seconds = (
        maximum_published_objects
        * conservative_attempts
        * (storage.connect_timeout_seconds + storage.read_timeout_seconds)
    )
    retry_backoff_margin_seconds = 60 * 60

    assert MEDIA_ARTIFACT_PUBLICATION_LEASE.total_seconds() > configured_io_seconds + retry_backoff_margin_seconds
    with pytest.raises(ValueError, match="less than or equal to 60"):
        ObjectStorageConfig(connect_timeout_seconds=61)
    with pytest.raises(ValueError, match="less than or equal to 3600"):
        ObjectStorageConfig(read_timeout_seconds=3601)


@pytest.mark.parametrize(
    ("field", "url"),
    [
        ("mojang_profile_url", "https://attacker.example/mojang"),
        ("discord_api_url", "https://discord.example/api"),
        ("discord_authorize_url", "http://fake-upstream.internal/authorize"),
    ],
)
def test_upstream_http_rejects_non_official_remote_overrides(field: str, url: str) -> None:
    with pytest.raises(ValueError, match="loopback"):
        UpstreamHttpConfig.model_validate({field: url})


def test_upstream_http_rejects_loopback_queries_and_credentials() -> None:
    with pytest.raises(ValueError, match="query or fragment"):
        UpstreamHttpConfig.model_validate({"discord_api_url": "http://127.0.0.1:8102/api?credential=leak"})
    with pytest.raises(ValueError, match="loopback"):
        UpstreamHttpConfig.model_validate({"mojang_profile_url": "http://user:password@127.0.0.1:8101/profile"})


def test_application_config_groups_and_resolves_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, dotenv: Path
) -> None:
    _set_environment(
        monkeypatch,
        SQUID_DISCORD_TOKEN="discord-token",
        SQUID_DATABASE_LISTENER_URL="postgresql://listener:password@database.example/squid",
        SQUID_API_SECRET="api-secret",
        SQUID_API_PORT="9000",
        SQUID_DEVELOPMENT_MODE="true",
        SQUID_OPENAI_API_KEY="text-key",
        SQUID_OPENAI_BASE_URL="https://text.example/v1",
        SQUID_EMBEDDING_API_KEY="embedding-key",
        SQUID_EMBEDDING_BASE_URL="https://embedding.example/v1",
        SQUID_EMBEDDING_MODEL="embedding-model",
        SQUID_LOG_DIRECTORY=str(tmp_path),
        SQUID_BOT_LOG_FILE="bot/discord.log",
        SQUID_API_LOG_FILE="api.log",
        SQUID_API_ACCESS_LOG_FILE="access.log",
        SQUID_BUILD_COMMIT_HASH="abcdef123456",
        SQUID_BUILD_COMMIT_MESSAGE="configuration rewrite",
        SQUID_NOTIFICATION_PUBLIC_SITE_URL="https://catalogue.example/",
        SQUID_OBSERVABILITY_ENABLED="true",
        SQUID_OBSERVABILITY_ENDPOINT="http://collector.example:4318",
        SQUID_OBSERVABILITY_HEADERS='{"Authorization":"secret-token"}',
        SQUID_OBSERVABILITY_SAMPLE_RATIO="0.25",
        SQUID_OBSERVABILITY_SERVICE_NAME="custom-squid",
        SQUID_OBSERVABILITY_ENVIRONMENT="staging",
        SQUID_OBSERVABILITY_RELEASE="abcdef123456",
    )

    config = load_application_config(dotenv_path=dotenv)

    assert isinstance(config, ApplicationConfig)
    assert config.database.url.get_secret_value() == BASE_ENVIRONMENT["SQUID_DATABASE_URL"]
    assert config.database.listener_url is not None
    assert config.database.listener_url.get_secret_value() == "postgresql://listener:password@database.example/squid"
    assert config.runtime.openai.api_key is not None
    assert config.runtime.openai.api_key.get_secret_value() == "text-key"
    assert config.runtime.embeddings.api_key is not None
    assert config.runtime.embeddings.api_key.get_secret_value() == "embedding-key"
    assert str(config.runtime.embeddings.base_url) == "https://embedding.example/v1"
    assert config.runtime.embeddings.model == "embedding-model"
    assert config.bot_process().logging.root_level == "INFO"
    assert config.bot_process().logging.log_file == "bot/discord.log"
    assert config.api_process().api.port == 9000
    active_key_id = BASE_ENVIRONMENT["SQUID_API_IDEMPOTENCY_ACTIVE_KEY_ID"]
    assert config.api_process().api.key_pepper.get_secret_value() == BASE_ENVIRONMENT["SQUID_API_KEY_PEPPER"]
    assert config.api_process().api.idempotency_encryption.decoded_keys() == {active_key_id: b"0" * 32}
    runtime_encryption = config.api_process().runtime.idempotency_encryption
    assert runtime_encryption is not None
    assert runtime_encryption.active_key_id == active_key_id
    assert "MDAwMDAw" not in repr(config.api_process().api)
    assert config.api_process().logging.access_log_file == "access.log"
    assert config.build.commit_hash == "abcdef123456"
    for process_config in (config.bot_process(), config.api_process(), config.worker_process()):
        assert str(process_config.notification.public_site_url) == "https://catalogue.example/"
        assert process_config.observability.enabled is True
        assert str(process_config.observability.endpoint) == "http://collector.example:4318/"
        assert process_config.observability.headers["Authorization"].get_secret_value() == "secret-token"
        assert process_config.observability.sample_ratio == 0.25
        assert process_config.observability.service_name == "custom-squid"
        assert process_config.observability.environment == "staging"
        assert process_config.observability.release == "abcdef123456"
        assert "secret-token" not in repr(process_config.observability)
    assert EMBEDDING_DIMENSION == 1536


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


@pytest.mark.parametrize(
    "settings",
    [
        {"SQUID_CLI_AUTH_PEPPER": "cli-auth-pepper-with-at-least-32-bytes"},
        {"SQUID_CLI_AUTH_VERIFICATION_URI": "https://catalogue.example/cli/link"},
        {
            "SQUID_CLI_AUTH_PEPPER": "cli-auth-pepper-with-at-least-32-bytes",
            "SQUID_CLI_AUTH_VERIFICATION_URI": "http://catalogue.example/cli/link",
        },
        {
            "SQUID_CLI_AUTH_PEPPER": "too-short",
            "SQUID_CLI_AUTH_VERIFICATION_URI": "https://catalogue.example/cli/link",
        },
    ],
)
def test_cli_auth_requires_a_complete_strong_https_device_flow(
    monkeypatch: pytest.MonkeyPatch,
    settings: dict[str, str],
    dotenv: Path,
) -> None:
    _set_environment(monkeypatch, SQUID_API_SECRET="api-secret", **settings)

    with pytest.raises(ConfigurationError) as exc_info:
        load_api_process_config(dotenv_path=dotenv)

    assert any(issue["field"].startswith("cli_auth") for issue in _issues(exc_info.value))


def test_enabled_schematic_rendering_requires_a_pack(monkeypatch: pytest.MonkeyPatch, dotenv: Path) -> None:
    _set_environment(monkeypatch, SQUID_DISCORD_TOKEN="discord-token", SQUID_SCHEMATIC_RENDER_ENABLED="true")

    with pytest.raises(ConfigurationError) as exc_info:
        load_bot_process_config(dotenv_path=dotenv)

    assert any(issue["field"] == "schematic" for issue in _issues(exc_info.value))


def test_remote_schematic_render_pack_requires_a_sha256(monkeypatch: pytest.MonkeyPatch, dotenv: Path) -> None:
    _set_environment(
        monkeypatch,
        SQUID_DISCORD_TOKEN="discord-token",
        SQUID_SCHEMATIC_RENDER_PACK_URL="https://packs.example/vanilla.zip",
    )

    with pytest.raises(ConfigurationError) as exc_info:
        load_bot_process_config(dotenv_path=dotenv)

    assert any(issue["field"] == "schematic" for issue in _issues(exc_info.value))


def test_process_loaders_require_only_their_own_transport(monkeypatch: pytest.MonkeyPatch, dotenv: Path) -> None:
    _set_environment(monkeypatch, SQUID_DISCORD_TOKEN="discord-token")
    assert load_bot_process_config(dotenv_path=dotenv).discord.token.get_secret_value() == "discord-token"

    monkeypatch.delenv("SQUID_DISCORD_TOKEN")
    monkeypatch.setenv("SQUID_API_SECRET", "api-secret")
    assert load_api_process_config(dotenv_path=dotenv).api.secret.get_secret_value() == "api-secret"


@pytest.mark.parametrize("source", ["environment", "dotenv"])
def test_strict_unknown_environment_keys_fail_without_exposing_values(
    monkeypatch: pytest.MonkeyPatch, dotenv: Path, source: str
) -> None:
    secret_value = "must-not-appear-in-diagnostics"
    _set_environment(
        monkeypatch,
        SQUID_DISCORD_TOKEN="discord-token",
        SQUID_STRICT_UNKNOWN_KEYS="true",
    )

    if source == "environment":
        monkeypatch.setenv("SQUID_SCHEMATIC_WORKRES", secret_value)
    else:
        dotenv.write_text(f"SQUID_SCHEMATIC_WORKRES={secret_value}\n", encoding="utf-8")

    with pytest.raises(ConfigurationError) as exc_info:
        load_bot_process_config(dotenv_path=dotenv)

    assert _issues(exc_info.value) == [
        {
            "field": "SQUID_SCHEMATIC_WORKRES",
            "message": "Unknown configuration key; did you mean SQUID_SCHEMATIC_WORKERS?",
            "type": "unknown_key",
        }
    ]
    assert secret_value not in str(exc_info.value.context)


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


def test_a_configuration_failure_exits_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    dotenv: Path,
) -> None:
    """Entrypoints load settings before logging exists, so the report goes to stderr."""
    _set_environment(monkeypatch, SQUID_API_PORT="65536")

    with pytest.raises(SystemExit) as exit_info:
        load_or_exit(partial(load_api_process_config, dotenv_path=dotenv))

    assert exit_info.value.code == 1
    assert "  - SQUID_API_PORT: " in capsys.readouterr().err


@pytest.mark.parametrize("log_file", ["/absolute/application.log", "../outside.log"])
def test_log_files_must_stay_beneath_log_directory(
    monkeypatch: pytest.MonkeyPatch,
    log_file: str,
    dotenv: Path,
) -> None:
    _set_environment(
        monkeypatch,
        SQUID_DISCORD_TOKEN="discord-token",
        SQUID_BOT_LOG_FILE=log_file,
    )

    with pytest.raises(ConfigurationError) as exc_info:
        load_bot_process_config(dotenv_path=dotenv)

    assert any(issue["field"] == "bot.log_file" for issue in _issues(exc_info.value))
