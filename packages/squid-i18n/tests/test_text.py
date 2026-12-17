"""Literal construction and deferred template composition."""

from datetime import UTC, datetime

import pytest

from squid_i18n import (
    NEUTRAL,
    Localization,
    Text,
    command_mention,
    discord_text,
    emoji_text,
    localization_scope,
    md,
    resolve_text,
    source_text,
    spoiler,
    strikethrough,
    strong,
    subtext,
    timestamp_text,
    tr,
    underline,
)


def test_template_preserves_structure_and_resolves_for_each_reader() -> None:
    greeting = tr("Hello", key="greeting")
    status = md("**Ready**")
    name = "*Ann*"
    text = Text(t"**{greeting}** {name}: {status}")

    with localization_scope(Localization("fr", ("greeting = Bonjour",))):
        assert text.resolve() == r"\*\*Bonjour\*\* \*Ann\*: **Ready**"
    assert source_text(text, format="plain") == "**Hello** *Ann*: Ready"
    assert text.resolve() == r"\*\*Hello\*\* \*Ann\*: **Ready**"


def test_template_rejects_eager_formatting_of_deferred_text() -> None:
    greeting = tr("Hello", key="greeting")
    with pytest.raises(TypeError, match="stays deferred"):
        Text(t"{greeting!s}")
    with pytest.raises(TypeError, match="stays deferred"):
        Text(t"{greeting:>10}")


@pytest.mark.parametrize("emoji", ["<:squid:123>", "<a:squid:123>"])
def test_custom_emoji_survives_discord_rendering_and_has_a_portable_label(emoji: str) -> None:
    value = md(t"**Vote:** {emoji_text(emoji)}")
    assert discord_text(resolve_text(value, NEUTRAL)) == f"**Vote:** {emoji}"
    assert source_text(value, format="plain") == "Vote: :squid:"


def test_markdown_template_formats_bound_code_without_parsing_its_delimiters() -> None:
    path = "a`b **literal**"
    value = md(t"**Path:** `{path}`")
    assert discord_text(resolve_text(value, NEUTRAL)) == "**Path:** `` a`b **literal** ``"


def test_authored_subtext_is_rejected_but_interpolated_text_is_not() -> None:
    with pytest.raises(ValueError, match="subtext"):
        md("Saved.\n-# Reopen later.").resolve()
    reply = "-# a reader's message"
    assert md(t"{reply}").resolve() == reply


def test_discord_only_styles_render_for_discord_and_fall_back_in_commonmark() -> None:
    value = strong(Text("Small ") + underline("2x2") + " Door") + " " + subtext("3x4\nBy " + underline("Ann")) + " more"
    assert discord_text(resolve_text(value, NEUTRAL)) == "**Small __2x2__ Door**\n-# 3x4\n-# By __Ann__\nmore"
    assert source_text(value, format="markdown") == "**Small *2x2* Door** 3x4\nBy *Ann* more"

    when = timestamp_text(datetime(2026, 1, 1, tzinfo=UTC), style="S")
    value = Text.join(" ", (strikethrough("1.2s"), spoiler("*x*"), command_mention("build submit", 7), when))
    assert discord_text(resolve_text(value, NEUTRAL)) == r"~~1.2s~~ ||\*x\*|| </build submit:7> <t:1767225600:S>"
    assert source_text(value, format="markdown") == r"~~1.2s~~ \*x\* `/build submit` 2026-01-01T00:00:00+00:00"
