"""Fresh, disposable Discord screens for each preview tab."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, override

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.showcase.catalogue import CataloguePreview
from squid.bot.showcase.review import Reviewer, ReviewerPanel, ReviewRoom
from squid.bot.submission.ui.build_edit import BuildEditScreen
from squid.bot.submission.ui.impact import ImpactScreen
from squid.core.builds.domain import BuildStatus
from squid.core.records.application.preview import BuildProposal, PreviewRecord, RecordPreview, RecordPreviews
from squid.core.records.domain import RecordCriterion
from tests.support.build_editor import BuildEditor, example_door
from tests.support.catalogue import catalogue_name


class SampleRecords(RecordPreviews):
    def __init__(self) -> None:
        self.records = (
            PreviewRecord(
                None, "Java", catalogue_name("Smallest 2x2 door"), RecordCriterion.SMALLEST, None, "holds", (), ()
            ),
            PreviewRecord(
                None, "Java", catalogue_name("Fastest 2x2 door"), RecordCriterion.FASTEST, None, "undecided", (), ()
            ),
        )

    @override
    async def proposal(self, proposal: BuildProposal | None = None) -> RecordPreview:
        return RecordPreview(1, datetime.now(UTC), (), self.records, compared=True)


def editor(*, submitter: bool = False, staged: bool = False, conflict: bool = False) -> BuildEditScreen:
    build = example_door()
    if submitter:
        build.submission_status = BuildStatus.APPROVED
    screen = BuildEditor(build, showcase_only=submitter, records=SampleRecords()).screen
    if staged or conflict:
        screen.workspace.prefill({"description": "Opens in eight game ticks."})
    if conflict:
        # Simulate another save after the workspace captured its base revision.
        build.revision += 1
        screen.confirming = True
    return screen


class Counter(sd.Screen):
    count: int = sl.state(0)

    @override
    def render(self) -> sl.LayoutNode:
        return sl.section(
            sl.paragraph(str(self.count)),
            sl.actions(sl.action("Add", self.add, key="add"), key="counter-actions", overflow="menu"),
            title=sl.heading("Counter"),
        )

    async def add(self, _event: sl.PressEvent) -> None:
        self.count += 1


def reviewer_panel() -> ReviewerPanel:
    room = ReviewRoom()
    alice = Reviewer(1, "Alice")
    room.seats = (alice, Reviewer(2, "Bob"))
    return ReviewerPanel(room, alice, simulated=True)


type PreviewScreen = sd.Screen[Any, Any, Any]

SCREENS: dict[str, dict[str, Callable[[], PreviewScreen]]] = {
    "BuildEditScreen": {
        "Moderator": editor,
        "Unsaved changes": lambda: editor(staged=True),
        "Concurrent save": lambda: editor(conflict=True),
        "Submitter · tags only": lambda: editor(submitter=True),
    },
    "ImpactScreen": {"Two records": lambda: ImpactScreen(SampleRecords().proposal)},
    "catalogue": {"Sample catalogue": CataloguePreview},
    "review": {"Alice": reviewer_panel},
    "counter": {"Zero": Counter},
}
