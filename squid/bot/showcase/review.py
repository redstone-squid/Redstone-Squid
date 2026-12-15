"""Independent reviewer histories over one invocation's shared sample review."""

from dataclasses import dataclass, replace
from typing import Any, Literal, override

import squid_ui as ui
from squid.bot.showcase.inspector import InspectablePanel
from squid.bot.showcase.workbench import history_outcome
from squid.bot.ui import tr
from squid_reactivity import transaction
from squid_reactivity.transactions import Transaction, TransactionCommit
from squid_ui.ext.discord import Everyone, MessageRoot, Presented, Request, ResponseSpec, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target


@dataclass(frozen=True)
class Review:
    decision: str = "Pending"
    comment: str = ""


class Reviewer(ui.Reactive):
    """A separate cell per seat keeps one reviewer's undo away from another's work."""

    review: Review = ui.state(Review())
    name: str = ui.state("")

    def __init__(self, user_id: int, name: str) -> None:
        self.user_id = user_id
        self.name = name


class ReviewRoom(ui.Reactive):
    seats: tuple[Reviewer, ...] = ui.state(())
    closed: bool = ui.state(False)
    activity: tuple[str, ...] = ui.state(())

    def log(self, line: str) -> None:
        self.activity = (*self.activity[-5:], line)

    def totals(self) -> str:
        approved = sum(seat.review.decision == "Approved" for seat in self.seats)
        changes = sum(seat.review.decision == "Changes requested" for seat in self.seats)
        return f"{approved} approved · {changes} requested changes · {len(self.seats)} reviewers"


class ReviewForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"layout-review-review-sample-build = Review sample build")
    decision = ui.forms.ChoiceField(
        label=tr(t"layout-review-decision = Decision"),
        options=(
            ui.forms.ChoiceOption("approve", tr(t"layout-review-approve = Approve"), "Approved"),
            ui.forms.ChoiceOption(
                "changes", tr(t"layout-review-request-changes = Request changes"), "Changes requested"
            ),
        ),
    )
    comment = ui.forms.TextAreaField(label=tr(t"layout-review-comment = Comment"), required=False, maximum=400)

    def __init__(self, panel: ReviewerPanel) -> None:
        review = panel.seat.review
        super().__init__(
            decision=review.decision if review.decision != "Pending" else "Approved", comment=review.comment
        )
        self.panel = panel

    @override
    def validate(self) -> tuple[ui.forms.FormIssue, ...]:
        if self.decision == "Changes requested" and not self.comment:
            return (
                ui.forms.FieldError(
                    ReviewForm.comment,
                    message=tr(t"layout-review-describe-the-change-you-want = Describe the change you want."),
                ),
            )
        return ()

    @override
    async def on_submit[ContextT](self, event: ui.SubmitEvent[ContextT]) -> None:
        # The room can close while a modal is open, after the opening guard ran.
        if self.panel.room.closed:
            await event.notice(tr(t"layout-review-this-review-room-has-closed = This review room has closed."))
            return
        self.panel.seat.review = Review(self.decision, self.comment or "")
        self.panel.history.record(event.transaction, tr(t"layout-review-edit-review = Edit review"))
        self.panel.record_activity(event.transaction, f"{self.panel.seat.name}: {self.decision}")


class ReviewerPanel(InspectablePanel):
    policy = InspectablePanel.policy.overlay(ResponseSpec(session=SessionSpec("layout-reviewer")))

    history = ui.runtime.history(limit=10)
    notice: str = ui.state("Submit a review, then undo it. The other reviewer's contribution stays.")

    def __init__(self, room: ReviewRoom, seat: Reviewer, *, simulated: bool) -> None:
        self.room = room
        self.seat = seat
        self.simulated = simulated

    @override
    def render(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        review = self.seat.review
        controls = ui.HistoryControls(self.history, enabled=lambda: not self.room.closed, on_result=self._report)
        heading = ui.heading(f"{self.seat.name} · {'simulated reviewer' if self.simulated else 'reviewer'}")
        children: tuple[ui.ChildLike[ComponentsV2Target, Request], ...] = (
            ui.paragraph(self.room.totals()),
            ui.fields(
                ui.field(tr(t"layout-review-your-decision = Your decision"), review.decision),
                ui.field(tr(t"layout-review-your-comment = Your comment"), review.comment or "—"),
            ),
            ui.form_trigger(tr(t"layout-review-write-review = Write review"), ReviewForm(self), key="review"),
            ui.actions(
                ui.action(
                    tr(t"layout-review-approve = Approve"),
                    self._approve,
                    key="approve",
                    available=not self.room.closed,
                ),
                ui.action(
                    tr(t"layout-review-undo-mine = Undo mine"),
                    controls.undo,
                    key="undo",
                    available=controls.undo.available,
                ),
                ui.action(
                    tr(t"layout-review-redo-mine = Redo mine"),
                    controls.redo,
                    key="redo",
                    available=controls.redo.available,
                ),
                key="review-actions",
                overflow="menu",
            ),
            ui.note(self.notice),
            self.inspector(),
        )
        return ui.section(*children, title=heading, accent=ui.Tone.SUCCESS)

    @override
    def inspection_state(self) -> str:
        return (
            f"Seat: {self.seat.name} · decision={self.seat.review.decision}\n"
            f"Local history: undo={self.history.can_undo}, redo={self.history.can_redo}\n"
            f"Last notice: {self.notice}\nShared totals: {self.room.totals()}\n"
            "Each seat owns a separate shared cell. Undo records that seat, not the room totals."
        )

    def record_activity(self, action_transaction: Transaction, line: str) -> None:
        # Activity is an audit of actions, not part of a reviewer's undoable contribution.
        def committed(commit: TransactionCommit) -> None:
            with transaction("Log review activity", caused_by=commit.context):
                self.room.log(line)

        action_transaction.after_commit(committed)

    async def _approve(self, event: ui.PressEvent[Request]) -> None:
        if self.room.closed:
            return
        self.seat.review = replace(self.seat.review, decision="Approved")
        self.history.record(event.transaction, tr(t"layout-review-approve-build = Approve build"))
        self.record_activity(event.transaction, f"{self.seat.name}: Approved")

    async def _report(self, event: ui.HistoryEvent[Request]) -> None:
        self.notice = history_outcome(event.direction.capitalize(), event.result)
        if event.result.applied:
            self.record_activity(event.transaction, f"{self.seat.name}: {self.notice}")


class ReviewSummary(InspectablePanel):
    policy = InspectablePanel.policy.overlay(ResponseSpec(access=Everyone(), session=SessionSpec("layout-review")))

    def __init__(self, room: ReviewRoom, host_id: int, mode: Literal["simulated", "live"]) -> None:
        self.room = room
        self.host_id = host_id
        self.mode = mode
        self.panels: dict[int, MessageRoot] = {}

    @override
    def render(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        heading = ui.heading(tr(t"layout-review-review-room-flush-piston-door = Review room · Flush piston door"))
        children: tuple[ui.ChildLike[ComponentsV2Target, Request], ...] = (
            ui.paragraph(
                tr(
                    t"layout-review-demo-description = Disposable reviews of a 4x4x3 "
                    t"door opening in 16 ticks. This does not create a production vote."
                )
            ),
            ui.note(
                tr(t"layout-review-undo-example = Approve as Alice and Bob, then undo Alice. Bob's approval stays.")
                if self.mode == "simulated"
                else tr(
                    t"layout-review-join-hint = Join to open your own "
                    t"reviewer panel. Invite someone else to review too."
                )
            ),
            ui.paragraph(self.room.totals()),
            ui.bullets(
                *(f"{seat.name}: {seat.review.decision}" for seat in self.room.seats), key="reviewers", page_size=5
            )
            if self.room.seats
            else ui.note(tr(t"layout-review-waiting-for-reviewers = Waiting for reviewers.")),
            ui.heading(tr(t"layout-review-recent-activity = Recent activity")),
            ui.paragraph("\n".join(self.room.activity) or "No reviews yet."),
            ui.actions(
                ui.action(
                    tr(t"layout-review-join-review = Join review"),
                    self._join,
                    key="join",
                    available=self.mode == "live" and not self.room.closed,
                ),
                ui.action(
                    tr(t"layout-review-close-room-host-only = Close room · host only"),
                    self._close,
                    key="close",
                    available=not self.room.closed,
                ),
                key="room-actions",
                overflow="menu",
            ),
            self.inspector(),
        )
        return ui.section(*children, title=heading, accent=ui.AccentRole.BRAND)

    @override
    def inspection_state(self) -> str:
        return (
            f"Mode: {self.mode} · closed={self.room.closed}\n{self.room.totals()}\n"
            "Totals are derived from reviewer cells. These messages share local state, not network replicas."
        )

    async def _join(self, event: ui.PressEvent[Request]) -> None:
        if self.mode != "live" or self.room.closed:
            return
        user_id = int(event.actor.id)
        existing = self.panels.get(user_id)
        if existing is not None and not existing.finished:
            await event.notice(tr(t"layout-review-panel-exists = You already have a reviewer panel in this room."))
            return
        seat = next((seat for seat in self.room.seats if seat.user_id == user_id), None)
        if seat is None:
            seat = Reviewer(user_id, event.actor.display_name or f"User {user_id}")
        # Reviewers are participants in this room's session, not result-producing child flows.
        result = await event.context.respond(
            ReviewerPanel(self.room, seat, simulated=False),
            parent=event.context.root,
        )
        if isinstance(result, Presented):
            self.panels[user_id] = result.root
            if seat not in self.room.seats:
                self.room.seats = (*self.room.seats, seat)

    async def _close(self, event: ui.PressEvent[Request]) -> None:
        if int(event.actor.id) != self.host_id:
            await event.notice(tr(t"layout-review-close-forbidden = Only the host can close this room."))
            return
        self.room.closed = True
        self.complete(event, None)
