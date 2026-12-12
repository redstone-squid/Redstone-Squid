"""Check minimal portable nodes against the targets listed in _TARGETS.

Each supported pair must produce a nonempty body; known gaps must raise the recorded
error. The vocabulary check requires a fixture for every PortableNode member.
These examples do not cover every placement or parameter combination.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from types import UnionType
from typing import Any, TypeAliasType, get_args, get_origin

import pytest

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.authoring import adaptations, semantic
from squid_ui.authoring.semantic import PortableNode
from squid_ui.content.entity import EntityKind, EntityRef, EntityType
from squid_ui.content.temporal import ZonedDateTime
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.html import scene as html_scene
from squid_ui.ext.slack import scene as slack_scene
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.interactions import ActionEvent, SubmitEvent
from squid_ui.interactions.forms import FormSpec, TextField
from squid_ui.palette import Palette
from squid_ui.planning.pagination.reuse import AllocationMatch
from squid_ui.planning.target import AdapterProfile


async def _ignore(_event: object) -> None: ...


async def _pressed(_event: ActionEvent) -> None:
    pass


async def _submitted(_event: SubmitEvent) -> None:
    pass


_ASSET = sl.assets.Asset("report", "report.txt", "text/plain", sl.assets.InlineAsset(b"report"))
_FORM = FormSpec("Edit", (TextField("Name", "name"),))
_INSTANT = datetime(2026, 8, 27, 12, 0, tzinfo=UTC)


# One minimal instance per portable member, built through the public factories. Known
# target gaps are listed in _REFUSALS; the drift test keeps this table aligned with PortableNode.
_MINIMAL: dict[type, Callable[[], semantic.AnyLayoutNode]] = {
    semantic.Group: lambda: semantic.Group((sl.paragraph("grouped"),)),
    semantic.ActionRow: lambda: sl.action_row(sl.link("Example", "https://example.invalid", key="link")),
    semantic.Stack: lambda: sl.stack(sl.paragraph("stacked")),
    semantic.Cluster: lambda: sl.cluster(sl.paragraph("clustered")),
    semantic.Themed: lambda: sl.themed(Palette(brand=0x5865F2), sl.paragraph("themed")),
    semantic.Section: lambda: sl.section(sl.paragraph("body"), title=sl.heading("Section")),
    semantic.Article: lambda: sl.article(sl.heading("Article"), sl.paragraph("body")),
    semantic.Aside: lambda: sl.aside(sl.paragraph("aside")),
    semantic.Details: lambda: sl.details("More", sl.paragraph("hidden"), key="details"),
    semantic.Items: lambda: sl.items(
        sl.item("One", sl.paragraph("first"), key="one"),
        key="entries",
    ),
    semantic.Heading: lambda: sl.heading("Heading"),
    semantic.Paragraph: lambda: sl.paragraph("prose"),
    semantic.Divider: sl.divider,
    semantic.Note: lambda: sl.note("aside note"),
    semantic.List: lambda: sl.bullets("first", "second", key="list"),
    semantic.Fields: lambda: sl.fields(sl.field("Name", "Ada")),
    semantic.Table: lambda: sl.table(
        sl.columns(sl.column("Name"), sl.column("Score")),
        sl.table_row("Ada", "10"),
        key="scores",
    ),
    semantic.Quote: lambda: sl.quote("quoted", attribution="Ada"),
    semantic.Lines: lambda: sl.lines("first", "second"),
    semantic.Code: lambda: sl.code("x = 1", language="python"),
    semantic.Figure: lambda: sl.figure("https://example.invalid/i.png", caption="caption"),
    semantic.Media: lambda: sl.media("https://example.invalid/i.png", key="media"),
    semantic.Toggle: lambda: sl.toggle("Notify", key="toggle", on_change=_ignore),
    semantic.Download: lambda: sl.download(_ASSET, label="Report", key="download"),
    semantic.Status: lambda: sl.status("operational"),
    semantic.ProgressBar: lambda: sl.progress(0.5, label="Progress"),
    semantic.Metric: lambda: sl.metric(10, "Score"),
    semantic.Timestamp: lambda: sl.timestamp(_INSTANT),
    semantic.ZonedTimestamp: lambda: sl.zoned_timestamp(ZonedDateTime(_INSTANT, "Europe/Berlin")),
    semantic.FormTrigger: lambda: sl.form_trigger("Edit", _FORM, key="form", on_submit=_submitted),
    semantic.Actions: lambda: sl.actions(
        sl.action("Go", _pressed, key="go"),
        key="actions",
        overflow="menu",
    ),
    semantic.ChoiceWindow: lambda: sl.choices(sl.choice("Yes", key="yes"), key="choose", on_change=_ignore).windowed(
        sl.bullets(sl.bullet("Yes", key="yes"), key="rows")
    ),
    semantic.Choices: lambda: sl.choices(sl.choice("Yes", key="yes"), key="choices", on_change=_ignore),
    semantic.EntityPicker: lambda: sl.entity_picker(
        sl.entity_choice(EntityRef(EntityKind.USER, 1), "Ada"),
        key="entities",
        entity_type=EntityType.USER,
        on_change=_ignore,
    ),
    semantic.RoutedChoices: lambda: sl.routed_choices(sl.choice("Yes", key="yes"), key="routed", route_id="r:choices"),
    semantic.Navigation: lambda: sl.navigation(
        sl.nav_option("Home", key="home"),
        sl.nav_option("Away", key="away"),
        key="nav",
    ),
    adaptations.Truncated: lambda: sl.paragraph("truncatable").truncate(),
    adaptations.Spilled: lambda: sl.paragraph("spillable").spill(),
    adaptations.OptionalContent: lambda: sl.paragraph("optional").optional(),
    adaptations.BestEffort: lambda: sl.paragraph("best effort").best_effort(),
    adaptations.Intact: lambda: sl.paragraph("intact").intact(),
    adaptations.Budgeted: lambda: sl.paragraph("budgeted").budget(min=0, prefer=200),
    adaptations.Unbreakable: lambda: sl.paragraph("atomic").unbreakable(),
    adaptations.KeepWithNext: lambda: sl.paragraph("attached").keep_with_next(),
    semantic.Paginated: lambda: sl.paginated(sl.paragraph("body"), key="region", title="Region"),
    adaptations.Paged: lambda: sl.paragraph("paged").paged(key="pager", chars=200).node,
    semantic.FallbackContent: lambda: sl.fallback(sl.paragraph("primary"), sl.paragraph("alternate")),
}

_TARGETS: dict[str, Callable[[], Any]] = {
    "html": lambda: squid_ui.ext.html.target(),
    "discord-v2": lambda: components_v2_target(AdapterProfile(DiscordAdapter, "conformance", ">=1")),
    "discord-classic": lambda: classic_target(AdapterProfile(DiscordAdapter, "conformance", ">=1")),
    "slack-message": lambda: squid_ui.ext.slack.message_target(
        adapter=AdapterProfile(SlackAdapter, "conformance", ">=1")
    ),
    "slack-home": lambda: squid_ui.ext.slack.home_target(adapter=AdapterProfile(SlackAdapter, "conformance", ">=1")),
}

# Character-only wrappers require a shared character axis. Use resource budgets
# and regions on targets whose capacity is distributed across blocks or embeds.
_REFUSALS: dict[tuple[type, str], str] = {
    (node, target): "composition search requires unsupported vocabulary or resource axes"
    for node in (adaptations.Budgeted, adaptations.Paged)
    for target in ("discord-classic", "slack-message", "slack-home")
}


def _members(annotation: object) -> set[type]:
    if isinstance(annotation, TypeAliasType):
        return _members(annotation.__value__)
    if isinstance(annotation, UnionType):
        return {member for arg in get_args(annotation) for member in _members(arg)}
    if isinstance(annotation, type):
        return {annotation}
    origin = get_origin(annotation)
    if isinstance(origin, type):
        return {origin}
    if isinstance(origin, TypeAliasType):
        return _members(origin)
    message = f"unexpected union member {annotation!r}"
    raise AssertionError(message)


def test_the_minimal_table_covers_the_portable_union_exactly() -> None:
    assert _members(PortableNode) == set(_MINIMAL)


@pytest.mark.parametrize("member", _MINIMAL, ids=lambda member: member.__name__)
def test_portable_allocation_reuse(member: type) -> None:
    node = _MINIMAL[member]()
    assert isinstance(node, member)
    document = sl.Document.of(node)
    # These fixtures leave visibility or navigation to mutable session state.
    session_owned = {semantic.Items, semantic.Details, semantic.Navigation}
    assert (AllocationMatch.compare(document, document) is not None) == (member not in session_owned)


def _non_trivial(body: object) -> bool:
    match body:
        case html_scene.HtmlBody(children=children) | discord_scene.ComponentsV2(children=children):
            return bool(children)
        case discord_scene.ClassicMessage(content=content, embeds=embeds, rows=rows):
            return bool(content or embeds or rows)
        case slack_scene.SlackMessage(text=text, blocks=blocks):
            return bool(text or blocks)
        case slack_scene.SlackHomeView(blocks=blocks):
            return bool(blocks)
        case _:
            message = f"unknown scene body {type(body).__name__}"
            raise AssertionError(message)


@pytest.mark.parametrize("target_name", _TARGETS)
@pytest.mark.parametrize("member", _MINIMAL, ids=lambda member: member.__name__)
def test_every_portable_node_plans_on_every_target(member: type, target_name: str) -> None:
    refusal = _REFUSALS.get((member, target_name))
    build = _MINIMAL[member]
    target = _TARGETS[target_name]()
    if refusal is not None:
        with pytest.raises(Exception, match=refusal):
            sl.planning.plan(build(), target=target)
        return

    result = sl.planning.plan(build(), target=target)

    assert _non_trivial(result.scene.body), f"{member.__name__} planned to an empty {target_name} body"


@pytest.mark.parametrize("member", (semantic.Details, semantic.Toggle, semantic.Navigation), ids=lambda m: m.__name__)
def test_stateful_nodes_bind_the_same_action_keys_on_every_target(member: type) -> None:
    # Rebinding after a replan only finds its handler because every target derives the
    # same action keys from the same document.
    build = _MINIMAL[member]
    bindings = {name: set(sl.planning.plan(build(), target=make()).bindings) for name, make in _TARGETS.items()}

    first, *rest = bindings.values()
    assert all(current == first for current in rest), bindings
