"""Rich native text uses legal fragments without rewriting inline identities."""

from datetime import UTC, datetime
from typing import Any

import pytest

import squid_ui as sl
from squid_i18n import tree
from squid_ui import scene
from squid_ui.content.text import NEUTRAL, Text, resolve_text, timestamp_text
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.planning.text_presentations import join_text, text_fragments
from squid_ui.presentation_state import PresentationState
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
    entries = (sl.strong("First"), sl.text_link("Docs", "https://example.com"), sl.mention(123456789))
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


def test_long_styled_link_fragments_rejoin_without_literal_markdown_markers() -> None:
    label = "abcdefghij" * 8
    node = native.Text(sl.strong(sl.text_link(label, "https://example.com"))).paged(key="rich")
    result = plan(node, target=components_v2_target(ADAPTER, limits=V2Limits(total_text=70)), strict=True)
    assert result.certificate is CertificateScope.FAMILY
    identity = next(iter(retained_allocation(result).regions))
    reconstructed = ""
    for index in range(len(retained_allocation(result).regions[identity].cuts)):
        page = result.for_page({identity: index})
        content = content_text(page.scene.body)
        nodes = tree.parse((content,))
        assert len(nodes) == 1 and nodes[0].kind == "strong"
        assert len(nodes[0].children) == 1 and nodes[0].children[0].kind == "link"
        assert dict(nodes[0].children[0].attrs)["href"] == "https://example.com"
        reconstructed += tree.plain(nodes[0])
    assert reconstructed == label


@pytest.mark.parametrize(
    "entry",
    [sl.mention(123456789), sl.emoji_text("<:squid:123456789>"), timestamp_text(datetime(2026, 1, 1, tzinfo=UTC))],
)
def test_fragment_boundaries_never_split_inline_entity_identity(entry: Text) -> None:
    nodes = resolve_text(Text("before") + entry + "after", NEUTRAL).nodes
    fragments = text_fragments(nodes, 3)
    entities = [node for piece in fragments for node in piece if node.kind in ("mention", "emoji", "timestamp")]
    original = [node for node in nodes if node.kind in ("mention", "emoji", "timestamp")]
    assert entities == original
    merged: tuple[tree.Node, ...] = ()
    for fragment in fragments:
        merged = join_text(merged, fragment)
    assert tree.markdown(merged, discord=True) == tree.markdown(nodes, discord=True)


@pytest.mark.parametrize("node", [sl.code("a" * 10000), native.Code("a" * 10000)])
def test_standalone_code_certifies_every_page_of_a_long_line(node: sl.semantic.Code | native.Code) -> None:
    result = plan(node, target=components_v2_target(ADAPTER), nav=sl.nav.jump)
    assert result.certificate is CertificateScope.FAMILY
    ((identity, region),) = retained_allocation(result).regions.items()
    assert len(region.cuts) == 3
    pages = [content_text(result.for_page({identity: index}).scene.body) for index in range(3)]
    assert all(len(page) <= 4000 for page in pages)
    assert "".join(page.removeprefix("```\n").removesuffix("\n```") for page in pages) == "a" * 10000


def test_unbreakable_code_does_not_gain_implicit_navigation() -> None:
    with pytest.raises(sl.planning.CompositionInfeasibleError) as caught:
        plan(sl.code("x" * 5000).unbreakable(), target=components_v2_target(ADAPTER), nav=sl.nav.jump)
    assert caught.value.diagnostics.unavoidable_overflow


def test_static_code_overflow_does_not_explore_unrelated_menu_partitions() -> None:
    async def select(event: sl.ChoiceEvent) -> None:
        pytest.fail("planning cannot select an option")

    picker = sl.choices(*(sl.choice(str(i), key=str(i)) for i in range(8)), key="section", on_change=select)
    with pytest.raises(sl.planning.CompositionInfeasibleError) as caught:
        plan((picker, sl.code("x" * 3000), sl.code("y" * 2000)), target=components_v2_target(ADAPTER))
    diagnostics = caught.value.diagnostics
    (overflow,) = diagnostics.unavoidable_overflow
    assert (overflow.axis, overflow.used, overflow.capacity) == ("display_text", 5016, 4000)
    assert diagnostics.target_evaluations == 1


def test_rich_code_pages_repeat_fences_and_keep_literal_source() -> None:
    lines = [f"print({index})" for index in range(40)]
    node = native.Code(sl.strong("\n".join(lines)), lang="py").paged(key="code")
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


async def ignore_turn(event: sl.PageEvent) -> None:
    pass


def test_controlled_rich_pages_reuse_allocation_with_the_current_owner_value() -> None:
    session = PresentationState()
    entries = (sl.strong("First"), sl.strong("Second"), sl.strong("Third"))

    def node(page: int):
        return native.Lines(entries).paged(key="rich", page_size=1, page=page, on_change=ignore_turn)

    first = plan(node(0), target=TARGETS[0], session=session)
    session.apply_updates(first.session_updates)
    second = plan(node(1), target=TARGETS[0], session=session)
    assert retained_allocation(second) is retained_allocation(first)
    assert content_text(second.scene.body) == "**Second**"
    assert "rich" not in session.cursors


def test_paged_code_breaks_between_lines_and_can_open_on_its_last_page() -> None:
    lines = [f"frame {index:02}" for index in range(40)]
    node = native.Code("\n".join(lines)).paged(key="trace", page=-1)
    result = plan(node, target=components_v2_target(ADAPTER, limits=V2Limits(total_text=200)), strict=True)
    assert result.certificate is CertificateScope.FAMILY
    identity = next(iter(retained_allocation(result).regions))
    pages = [
        content_text(retained_allocation(result).select({identity: index}).scene.body)
        for index in range(len(retained_allocation(result).regions[identity].cuts))
    ]
    assert len(pages) > 1
    assert content_text(result.scene.body) == pages[-1]
    bodies = [page.removeprefix("```\n").removesuffix("\n```").strip("\n").split("\n") for page in pages]
    assert [line for body in bodies for line in body] == lines
