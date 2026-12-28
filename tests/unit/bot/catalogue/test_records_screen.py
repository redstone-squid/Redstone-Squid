"""The records diagnostics and maintenance workspace."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import override

import pytest

from squid.bot.catalogue.records import RecordsScreen
from squid.bot.utils.permissions import Grants
from squid.core.actors import ActingContext, Actor, UserActor, current_acting_context
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_INSPECT, RECORD_ENTRY_REBUILD
from squid.core.records.application import (
    RebuildSummary,
    RecordAdministrationService,
    RecordGap,
    RecordNameDiagnostic,
    RecordService,
)
from squid.core.records.domain import BuildKind, RecordCriterion, RecordFact
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.suggestions.domain import Suggestion
from squid_ui.ext.discord import Owner
from squid_ui.ext.discord.testing import assert_within_limits, commit_render, delivered_to, message_harness, stage
from squid_ui.testing import RecordingResponder, labels, press, press_event, render_tree, submit, submit_event
from tests.support.acting import ActorBound
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient, make_layout_bot
from tests.support.services import bot_application

pytestmark = pytest.mark.usefixtures("discord_screen_context")


class RecordRecorder(RecordService):
    def __init__(self) -> None:
        self.lookup: tuple[CategoryIdentity, bool] | None = None
        self.gap_reads = 0
        self.recompute_calls: list[int] = []

    @override
    async def gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordGap]:
        self.gap_reads += 1
        return (
            RecordGap(
                1,
                catalogue_name("Smallest door"),
                RecordCriterion.SMALLEST,
                (7,),
                (RecordFact.FIXED_VOLUME,),
                BuildKind.DOOR,
            ),
        )

    @override
    async def title_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordNameDiagnostic]:
        return (RecordNameDiagnostic(2, "Unknown door", ({"code": "unknown"},), BuildKind.DOOR),)

    @override
    async def request_recompute(self, record_id: int) -> bool:
        self.recompute_calls.append(record_id)
        return True

    @override
    async def lookup_or_materialize(
        self, identity: CategoryIdentity, *, trapdoor: bool = False
    ) -> Mapping[RecordCriterion, int]:
        self.lookup = (identity, trapdoor)
        return {}


class ComputationRecorder(ActorBound, RecordAdministrationService):
    def __init__(self) -> None:
        self.rebuild_calls: list[tuple[BuildKind, ...]] = []
        self.actors: list[Actor] = []

    @override
    async def rebuild(self, *, kinds: Sequence[BuildKind] = tuple(BuildKind)) -> RebuildSummary:
        self.actors.append(self.acting_actor())
        self.rebuild_calls.append(tuple(kinds))
        return RebuildSummary((), records=4, changed=3, retired=1, with_gaps=1)


class Authorizer:
    def __init__(self, *, inspect: bool, rebuild: bool) -> None:
        self.inspect = inspect
        self.rebuild = rebuild

    async def __call__(self, node: PermissionNode) -> bool:
        if node is RECORD_ENTRY_INSPECT:
            return self.inspect
        assert node is RECORD_ENTRY_REBUILD
        return self.rebuild


@dataclass(frozen=True)
class ScreenHarness:
    screen: RecordsScreen
    records: RecordRecorder
    computation: ComputationRecorder


def make_screen(*, inspect: bool = True, rebuild: bool = True) -> ScreenHarness:
    records = RecordRecorder()
    computation = ComputationRecorder()

    return ScreenHarness(
        RecordsScreen(
            FakeClient.serving(bot_application(records=records, record_administration=computation)),
            grants=Grants(
                frozenset(
                    node for node, held in ((RECORD_ENTRY_INSPECT, inspect), (RECORD_ENTRY_REBUILD, rebuild)) if held
                ),
                Authorizer(inspect=inspect, rebuild=rebuild),
            ),
        ),
        records,
        computation,
    )


async def test_records_use_tabs_and_browsers_for_diagnostics() -> None:
    screen = make_screen().screen

    assert screen._gaps is not None
    assert screen._titles is not None
    assert screen._tabs is not None
    assert {"Missing evidence", "Unrecognised titles", "Recompute"} <= set(labels(render_tree(screen._tabs)))


async def test_lookup_requests_a_structured_opening() -> None:
    harness = make_screen()
    screen = harness.screen
    screen._restrictions = (Suggestion("7", "Flush"),)
    screen._build_tabs()
    responder = RecordingResponder()
    assert screen._tabs is not None
    await press(screen._tabs, "records-tabs.maintenance")

    root = make_layout_bot().ui.mount(screen, access=Owner(7), timeout=300)
    await root.send(delivered_to(message_harness()))
    view = commit_render(root)
    assert_within_limits(view)
    assert "Apply to existing category" in str(view.to_components())

    await submit(
        screen._tabs,
        "lookup",
        {"edition": "Bedrock", "orientation": "Trapdoor", "size": "3x3x1", "patterns": "20"},
        responder=responder,
    )

    assert harness.records.lookup == (
        CategoryIdentity(DoorShape("3x3", "Skydoor", (20,)), (7,), edition="Bedrock"),
        True,
    )
    assert len(responder.notices) == 1


async def test_rebuild_includes_every_record_kind() -> None:
    harness = make_screen()
    screen = harness.screen
    assert screen._tabs is not None
    await press(screen._tabs, "records-tabs.maintenance")

    context = ActingContext.direct(UserActor(discord_user_id=10))
    with current_acting_context.set(context):
        await submit(screen._tabs, "rebuild", {"kind": None})
    assert harness.computation.actors == [context.effective]

    assert harness.computation.rebuild_calls == [tuple(BuildKind)]


async def test_revoked_rebuild_permission_prevents_the_write() -> None:
    harness = make_screen(rebuild=False)
    screen = harness.screen
    responder = RecordingResponder()

    await screen._rebuild(submit_event({"kind": None}, responder=responder))

    assert harness.computation.rebuild_calls == []
    assert len(responder.notices) == 1


async def test_failed_diagnostics_offer_a_retry_and_leave_the_other_tabs_working() -> None:
    harness = make_screen()
    failures = [ConnectionError("database unavailable")]
    original_gaps = harness.records.gaps

    async def gaps(*, kind: BuildKind | None = None) -> Sequence[RecordGap]:
        if failures:
            raise failures.pop()
        return await original_gaps(kind=kind)

    harness.records.gaps = gaps
    async with stage(harness.screen) as ui:
        assert ui.has_text("Could not load these diagnostics.")
        await ui.press("records-tabs.maintenance")
        assert ui.is_visible("rebuild")
        await ui.press("records-tabs.gaps")
        await ui.press("diagnostics-retry")
        assert "## Records missing evidence" in ui.texts()


async def test_diagnostic_recompute_rechecks_permission() -> None:
    harness = make_screen()
    screen = harness.screen

    await screen._queue_category(42, press_event())
    assert harness.records.recompute_calls == [42]
    screen.grants = Grants(screen.grants.held, Authorizer(inspect=False, rebuild=True))
    await screen._queue_category(42, press_event())
    assert harness.records.recompute_calls == [42]


async def test_large_diagnostics_render_within_discord_limits() -> None:
    harness = make_screen()

    async def gaps(*, kind: BuildKind | None = None) -> Sequence[RecordGap]:
        return tuple(
            RecordGap(
                i,
                catalogue_name(f"Record category {i} with a descriptive title"),
                RecordCriterion.SMALLEST,
                (i,),
                (RecordFact.FIXED_VOLUME,),
                BuildKind.DOOR,
            )
            for i in range(1, 101)
        )

    harness.records.gaps = gaps
    root = make_layout_bot().ui.mount(harness.screen, access=Owner(7), timeout=300)
    await root.send(delivered_to(message_harness()))
    view = commit_render(root)
    assert_within_limits(view)
    assert "Record category 1" in str(view.to_components())
