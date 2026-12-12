"""Portable text composition and destination-specific serialization."""

from datetime import UTC, datetime

from squid_i18n import (
    Localization,
    Text,
    current_localization,
    discord_text,
    localization_scope,
    md,
    mention,
    plain,
    resolve_text,
    source_text,
    strong,
    timestamp_text,
    tr,
)


def discord(value: str | Text) -> str:
    return discord_text(resolve_text(value, current_localization()))


def french() -> Localization:
    return Localization("fr", ("test-hello = Bonjour\ntest-bye = Au revoir { $name }",))


def test_bindings_are_literal_and_mentions_are_neutralized_at_the_destination() -> None:
    title = "**surprise** @everyone <#123>"
    value = md(t"Build: {title}")
    assert source_text(value, format="plain") == "Build: " + title
    assert discord(value) == "Build: \\*\\*surprise\\*\\* @\u200beveryone \\<\u200b#123>"


def test_localization_scope_is_nested_and_reset_safe() -> None:
    first, second = Localization("first"), Localization("second")
    original = current_localization()
    with localization_scope(first):
        assert current_localization() is first
        with localization_scope(second):
            assert current_localization() is second
        assert current_localization() is first
    assert current_localization() is original


def test_markdown_fragments_cannot_complete_each_others_delimiters() -> None:
    joined = md("**") + tr("Hello", key="test-hello") + md("**")
    with localization_scope(french()):
        assert discord(joined) == r"\*\*Bonjour\*\*"
        assert discord(strong(tr("Hello", key="test-hello"))) == "**Bonjour**"


def test_mentions_and_timestamps_are_semantic_values() -> None:
    instant = datetime(2026, 8, 22, 14, 30, tzinfo=UTC)
    owner = mention(123)
    updated = timestamp_text(instant, style="R")
    value = tr(t"{owner} updated {updated}", key="updated")
    assert discord(value) == "<@123> updated <t:1787409000:R>"
    assert source_text(value, format="plain") == "@123 updated 2026-08-22T14:30:00+00:00"
    assert discord(plain(t"Updated {instant}")) == "Updated <t:1787409000:f>"
