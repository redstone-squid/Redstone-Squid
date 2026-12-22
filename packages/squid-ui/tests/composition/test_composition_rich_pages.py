"""Rich native text uses legal fragments without rewriting inline identities."""

from typing import Any

import pytest

import squid_ui as ui
from squid_i18n import tree
from squid_ui import scene
from squid_ui.content.text import NEUTRAL, resolve_text
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.pagination.navigation import default_nav
from squid_ui.planning.target import AdapterProfile, Target
from tests.support.planning import retained_allocation

ADAPTER = AdapterProfile(DiscordAdapter, "rich-pages", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [components_v2_target(ADAPTER), classic_target(ADAPTER)]


def content_text(body: scene.Body) -> str:
    if isinstance(body, discord_scene.ClassicMessage):
        return body.content or ""
    assert isinstance(body, discord_scene.ComponentsV2)
    return next(node.content for node in body.children if isinstance(node, discord_scene.Text))


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_count_pages_preserve_styled_links_and_inline_entities(target: Target[Any, Any, Any, Any]) -> None:
    entries = (ui.strong("First"), ui.text_link("Docs", "https://example.com"), ui.mention(123456789))
    node = native.Lines(entries).paged(key="rich", page_size=1)
    result = plan(node, target=target, strict=True)
    assert result.certificate is CertificateScope.FAMILY
    identity = next(iter(retained_allocation(result).regions))
    assert len(retained_allocation(result).regions[identity].cuts) == 3
    for index, entry in enumerate(entries):
        page = result.for_page({identity: index})
        expected = tree.markdown(resolve_text(entry, NEUTRAL).nodes, discord=True)
        assert expected in content_text(page.scene.body)
        assert not page.report.events


def test_rich_code_pages_repeat_fences_and_keep_literal_source() -> None:
    lines = [f"print({index})" for index in range(40)]
    node = native.Code(ui.strong("\n".join(lines)), lang="py").paged(key="code")
    result = plan(node, target=components_v2_target(ADAPTER, limits=V2Limits(total_text=200)))
    assert result.certificate is CertificateScope.FAMILY
    identity = next(iter(retained_allocation(result).regions))
    shown: list[str] = []
    for index in range(len(retained_allocation(result).regions[identity].cuts)):
        content = content_text(result.for_page({identity: index}).scene.body)
        assert content.startswith("```py\n") and content.endswith("\n```")
        assert "**" not in content
        shown.extend(content.removeprefix("```py\n").removesuffix("\n```").strip("\n").split("\n"))
    assert shown == lines


def test_colored_code_reopens_its_color_on_each_page_and_stays_within_the_limit() -> None:
    lines = [f"line {index:03}" for index in range(200)]
    red = ui.colored("\n".join(lines), ui.TextColor.RED)
    limits = V2Limits(total_text=500)
    result = plan(ui.code(t"{red}\nend"), target=components_v2_target(ADAPTER, limits=limits), nav=default_nav)
    identity = next(iter(retained_allocation(result).regions))
    shown = ""
    for index in range(len(retained_allocation(result).regions[identity].cuts)):
        content = content_text(result.for_page({identity: index}).scene.body)
        assert len(content) <= limits.total_text
        assert content.startswith("```ansi\n\x1b[31mline ")
        shown += content.removeprefix("```ansi\n").removesuffix("\n```").replace("\x1b[31m", "").replace("\x1b[0m", "")
    assert shown == "\n".join([*lines, "end"])

    with pytest.raises(ValueError, match="code block"):
        plan(ui.paragraph(red), target=components_v2_target(ADAPTER))


def test_truncated_code_beside_a_pager_fills_its_budget_without_exhausting_the_search() -> None:
    lines = "\n".join(f"line {index:04} of a long report" for index in range(700))
    log = ui.code(lines[:4000]).truncate(keep="tail").budget(prefer=800)
    result = plan(
        ui.stack(ui.code(lines).paged(key="report"), log),
        target=components_v2_target(ADAPTER),
        nav=default_nav,
    )
    assert result.report.search is not None and result.report.search.optimal
    assert len(retained_allocation(result).regions) == 1
    body = result.scene.body
    assert isinstance(body, discord_scene.ComponentsV2)
    texts = [node.content for node in body.children if isinstance(node, discord_scene.Text)]
    assert any(len(text) == 800 and text.startswith("```\n…") for text in texts)
