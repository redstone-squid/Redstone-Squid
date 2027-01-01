"""The staff review queues and duplicate resolution."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import KW_ONLY
from functools import partial
from typing import Any, Literal, Self, override

import squid_ui as ui
import squid_ui.ext.discord as sd
import squid_ui_widgets as widgets
from squid.bot.accounts.claims import ClaimReviewComponent
from squid.bot.accounts.identity import ensure_account
from squid.bot.actors import invocation_context
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.bot.catalogue.report_inbox import ReportInbox
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.page_source import PageSource
from squid.bot.routes import AppContent, AppNode, AppRequest, AppRoutes
from squid.bot.submission.ui.attachment_review import original_preview, review_attachments
from squid.bot.submission.ui.controls import edit_build
from squid.bot.submission.ui.saved_drafts import SavedDraftsScreen
from squid.bot.tag_review import TagNameReview
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants, enforce
from squid.core.actors import ActingContext, Actor
from squid.core.builds.application.moderation import PAGE_SIZE, BuildModeration, DuplicatePair, Queue, ReviewItem
from squid.core.builds.domain.door_needs import MissingDoorFact
from squid.core.builds.models import Build, Door
from squid.core.errors import AuthorizationError
from squid.core.permissions.domain.catalogue import (
    ACCOUNT_CLAIM_APPROVE,
    ACCOUNT_CLAIM_LIST,
    ACCOUNT_CLAIM_REJECT,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_RECLASSIFY,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_LIST,
    REPORT_RESOLVE,
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_LIST,
    TAG_PROPOSAL_REJECT,
)
from squid.core.review_queues import REVIEW_QUEUES, SubmissionQueue, pending_counts
from squid.core.review_queues import ReviewItem as SubmissionItem
from squid.core.submissions.application.reviews import ReviewReason
from squid_i18n import Text, timestamp_text
from squid_ui.ext.discord import (
    Cog,
    CommandResult,
    Option,
    PressEvent,
    Request,
    ResponseSpec,
    Screen,
    ScreenResultEvent,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.routing import RouteRef

router = AppRoutes()
type Node = ui.LayoutNode[ComponentsV2Target, AppRequest]

NEEDS = {
    MissingDoorFact.TILE: tr(t"moderation-tile = Unknown tile size"),
    MissingDoorFact.OPENING: tr(t"moderation-opening = No usable opening formula"),
    MissingDoorFact.VOLUME: tr(t"moderation-size = Unknown volume"),
    MissingDoorFact.LIMITS: tr(t"moderation-limits = Unknown size limits"),
}


_REASONS = {
    ReviewReason.REPLY: tr(t"review-waits-reply = Waiting for a reply"),
    ReviewReason.VOTE: tr(t"review-waits-vote = Vote open"),
    ReviewReason.DECISION: tr(t"review-waits-decision = Waiting for a decision"),
    ReviewReason.UNAPPLIED: tr(t"review-waits-unapplied = Passed, but never applied"),
}
_SUBMISSIONS = next(queue for queue in REVIEW_QUEUES if isinstance(queue, SubmissionQueue))

type ReviewTab = Literal["submissions", "reports", "cleanup", "tags"]


class _QueueSource(ui.sources.OffsetSource[ReviewItem]):
    def __init__(self, moderation: BuildModeration, category: Queue) -> None:
        self._moderation = moderation
        self._category = category
        self.previews: dict[int, ui.assets.Asset] = {}

    @override
    async def read(self, offset: int, limit: int) -> ui.sources.Slice[ReviewItem]:
        inbox = await self._moderation.inbox(self._category, offset)
        if self._category == Queue.FILES:
            previews = {}
            for item in inbox.items:
                failures = item.build.extra_info.get("attachment_failures", [])
                if failures and (
                    asset := await original_preview(failures[0], self._moderation.attachments, limit=2 * 1024 * 1024)
                ):
                    previews[item.build.id] = asset
            self.previews = previews
        return ui.sources.Slice(inbox.items, inbox.total)


class ReviewInbox(Screen[None, Any, RedstoneSquid]):
    """What staff have to decide, under the same four tabs as the website.

    Only Submissions and Reports have people waiting, so only they show how many. The screen opens
    on the first of them with work.
    """

    client: RedstoneSquid
    context: ActingContext
    actor: Callable[[], Awaitable[Actor]]
    _: KW_ONLY
    grants: Grants
    waiting: dict[str, int]
    """How many decisions people wait for, by the core queue's key."""
    first: ReviewTab | None = None

    policy = ResponseSpec(audience="personal", timeout=900)
    counts: dict[str, int] = ui.state(opaque=True)

    @override
    def setup(self) -> None:
        self.counts = self.waiting
        self.site = self.client.notification_site_url
        self.navigation = widgets.Navigation()
        self.confirmation = Confirmation(self.grants)
        application = self.client.application_for(self.context.effective)
        self.submissions = widgets.BrowseSession[SubmissionItem](
            PageSource(
                lambda selector, size: _SUBMISSIONS.items(application, selector, size, actor=self.context.effective)
            ),
            identity=lambda item: item.id,
            pagination=ui.pages.auto(size=PAGE_SIZE),
        )
        self.files = _QueueSource(application.build_moderation, Queue.FILES)
        self.queues = {
            queue: widgets.BrowseSession[ReviewItem](
                self.files if queue == Queue.FILES else _QueueSource(application.build_moderation, queue),
                identity=lambda item: str(item.build.id),
                pagination=ui.pages.auto(size=PAGE_SIZE),
            )
            for queue in Queue
        }
        self.reports = ReportInbox(self.client, self.context, self.grants, self.site)
        self.claims = ClaimReviewComponent(
            self.client, actor=self.actor, grants=self.grants, confirmation=self.confirmation
        )
        names = partial(
            TagNameReview, self.client, actor=self.actor, grants=self.grants, confirmation=self.confirmation
        )
        self.one_offs, self.names = names(one_off=True), names()
        self.report_tabs = widgets.Tabs[Any, AppRequest](self._report_tabs, key="reports")
        edits, tags = BUILD_SUBMISSION_EDIT in self.grants, TAG_PROPOSAL_LIST in self.grants
        self.cleanup_tabs = widgets.Tabs[Any, AppRequest](
            (
                edits and widgets.Tab("files", tr(t"review-tab-files = Files"), partial(self._queue, Queue.FILES)),
                edits
                and widgets.Tab(
                    "questions", tr(t"review-tab-questions = Questions"), partial(self._queue, Queue.QUESTIONS)
                ),
                tags and widgets.Tab("names", tr(t"review-tab-names = One-off tags"), self.one_offs),
            ),
            key="cleanup",
        )
        waiting = next((tab for tab in ("submissions", "reports") if self._count(tab)), None)
        shown = [tab.key for tab in self._tabs() if tab]
        self.tabs = widgets.Tabs[Any, AppRequest](
            self._tabs, key="queue", initial=self.first if self.first in shown else waiting
        )

    @router.route("/review")
    @classmethod
    async def open(cls, request: AppRequest, tab: ReviewTab | None = None) -> Self:
        await ensure_account(request)
        actor = await request.client.actors.resolve(request, refresh=True)
        grants = await Grants.load(
            request,
            BUILD_SUBMISSION_EDIT,
            BUILD_SUBMISSION_REJECT,
            BUILD_SUBMISSION_VIEW_PENDING,
            BUILD_SUBMISSION_RECLASSIFY,
            REPORT_LIST,
            REPORT_RESOLVE,
            ACCOUNT_CLAIM_LIST,
            ACCOUNT_CLAIM_APPROVE,
            ACCOUNT_CLAIM_REJECT,
            TAG_PROPOSAL_LIST,
            TAG_PROPOSAL_APPROVE,
            TAG_PROPOSAL_REJECT,
        )
        waiting = await pending_counts(request.client.application_for(actor), actor, backlog=False)
        if not waiting and TAG_PROPOSAL_LIST not in grants:
            raise AuthorizationError
        return cls(
            request.client,
            invocation_context().with_actor(actor),
            partial(request.client.actors.resolve, request, refresh=True),
            grants=grants,
            waiting=waiting,
            first=tab,
        )

    def _count(self, tab: str) -> int:
        return sum(self.counts.get(key, 0) for key in _WAITING[tab])

    def _label(self, name: Text, count: int) -> Text:
        return Text(t"{name} ({count})") if count else name

    def _tabs(self) -> Sequence[ui.Conditional[widgets.Tab[Any, AppRequest]]]:
        edits, tags = BUILD_SUBMISSION_EDIT in self.grants, TAG_PROPOSAL_LIST in self.grants
        return (
            (edits or BUILD_SUBMISSION_VIEW_PENDING in self.grants)
            and widgets.Tab(
                "submissions",
                self._label(tr(t"review-tab-submissions = Submissions"), self._count("submissions")),
                self._submissions,
            ),
            (edits or REPORT_LIST in self.grants or ACCOUNT_CLAIM_LIST in self.grants)
            and widgets.Tab(
                "reports",
                self._label(tr(t"review-tab-reports = Reports"), self._count("reports")),
                self._reports,
            ),
            (edits or tags) and widgets.Tab("cleanup", tr(t"review-tab-cleanup = Cleanup"), self.cleanup_tabs),
            tags and widgets.Tab("tags", tr(t"review-tab-tags = Tags"), self.names),
        )

    def _report_tabs(self) -> Sequence[ui.Conditional[widgets.Tab[Any, AppRequest]]]:
        return (
            REPORT_LIST in self.grants
            and widgets.Tab(
                "reports",
                self._label(tr(t"review-tab-member-reports = Member reports"), self.counts.get("reports", 0)),
                self.reports,
            ),
            ACCOUNT_CLAIM_LIST in self.grants
            and widgets.Tab(
                "claims",
                self._label(tr(t"review-tab-claims = Credit claims"), self.counts.get("claims", 0)),
                self.claims,
            ),
        )

    def _on_web(self, key: str, name: Text, path: str) -> ui.Conditional[AppNode]:
        """Link to a queue Discord has no screen for, while it holds work."""
        count = self.counts.get(key, 0)
        return (
            count > 0
            and self.site is not None
            and ui.action_row(ui.link(self._label(name, count), f"{self.site}{path}"))
        )

    async def _refresh(self, _event: PressEvent[RedstoneSquid]) -> None:
        actor = self.context.effective
        self.counts = await pending_counts(self.client.application_for(actor), actor, backlog=False)
        self.submissions.refresh()
        self.reports.cases.refresh()
        for browser in (*self.queues.values(), self.claims.browser.session):
            browser.refresh()
        for names in (self.names, self.one_offs):
            names.browser.session.refresh()

    def _submissions(self) -> AppContent:
        controls = self.submissions.controls(key="submissions")
        drafts = self.counts.get("attention", 0)
        return (
            *(
                (
                    controls.paginated(
                        *(self._submission(item) for item in controls.items),
                        empty=ui.note(tr(t"moderation-empty = Nothing to review here.")),
                    ),
                    *controls.feedback(),
                )
                if BUILD_SUBMISSION_VIEW_PENDING in self.grants
                else ()
            ),
            # Build-log posts wait there too, which the count leaves out.
            BUILD_SUBMISSION_EDIT in self.grants
            and ui.action_row(
                ui.action(
                    self._label(tr(t"moderation-drafts = Drafts to correct"), drafts),
                    SavedDraftsScreen.open.bind(inbox=True),
                )
            ),
            self._on_web("corrections", tr(t"review-corrections = Build-log edits"), "/review/submissions"),
        )

    def _submission(self, item: SubmissionItem) -> AppNode:
        assert item.submission is not None
        submission, reason = item.submission.submission, item.submission.reason
        name = item.build.catalogue_name.reference if item.build is not None else submission.title or ""
        name = truncate_display_text(name, 155)
        kind = tr(t"review-new-build = New build") if submission.kind == "new_build" else tr(t"review-edit = Edit")
        when = timestamp_text(submission.submitted_at, style="R")
        waits = None if reason is None else _REASONS[reason]
        return ui.stack(
            ui.paragraph(f"#{submission.build_id} · {name}"),
            ui.note(Text.join(" · ", [kind, *([waits] if waits is not None else []), when])),
            ui.action_row(
                # Discord shows a build as it is, so an edit's changes are only on the web.
                ui.link(
                    tr(t"review-open-edit = Review on web"),
                    f"{self.site}/review/submissions?item={submission.id}",
                )
                if submission.kind == "edit" and self.site is not None
                else ui.action(
                    tr(t"moderation-open = Review"),
                    BuildBrowseScreen.open_detail.bind(build_id=submission.build_id),
                )
            ),
            key=item.id,
        )

    def _reports(self) -> AppContent:
        return (
            self.report_tabs,
            self._on_web("versions", tr(t"review-versions = Version disputes"), "/review?tab=versions"),
        )

    async def _compare(self, keep: int, duplicate: int, event: PressEvent[RedstoneSquid]) -> None:
        async def merged(_event: ScreenResultEvent[None]) -> None:
            self.queues[Queue.QUESTIONS].refresh()

        await self.open_child(event, await MergePreview.load(event.context, keep, duplicate), on_result=merged)

    def _queue(self, queue: Queue) -> AppContent:
        controls = self.queues[queue].controls(key=f"{queue.value}-pages")
        return (
            controls.paginated(
                *(ui.stack(*self._item(queue, item), key=item.build.id) for item in controls.items),
                empty=ui.note(tr(t"moderation-empty = Nothing to review here.")),
            ),
            *controls.footer(),
            *controls.feedback(),
        )

    def _item(self, queue: Queue, item: ReviewItem) -> AppContent:
        build = item.build
        label = truncate_display_text(build_label(build).resolve(), 155)
        subtitle = build_subtitle(build)
        if subtitle:
            label += "\n" + truncate_display_text(subtitle.resolve(), 165)
        preview = self.files.previews.get(build.id) if queue == Queue.FILES else None
        page = f"/review/questions?page={item.position}"
        return (
            ui.paragraph(f"#{build.id} · {label}"),
            queue == Queue.QUESTIONS and ui.note(_questions(item)),
            preview is not None and ui.media(preview),
            ui.action_row(
                ui.action(tr(t"moderation-view = Open build"), BuildBrowseScreen.open_detail.bind(build_id=build.id)),
                queue == Queue.FILES
                and ui.action(
                    tr(t"moderation-media-fix = Fix attachments"), review_attachments.bind(build_id=build.id)
                ),
                queue == Queue.QUESTIONS
                and ui.action(tr(t"moderation-edit = Edit"), edit_build.bind(build_id=build.id)),
                queue == Queue.QUESTIONS
                and item.asked
                and self.site is not None
                and ui.link(tr(t"moderation-web = Answer on web"), f"{self.site}{page}"),
                *(
                    ui.action(tr(t"moderation-compare = Compare #{other}"), partial(self._compare, other, build.id))
                    for other in item.matches[:2]
                    if queue == Queue.QUESTIONS and BUILD_SUBMISSION_REJECT in self.grants
                ),
            ),
        )

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        ui.provide(widgets.navigation.current, self.navigation)
        return ScreenFrame(
            body=self.tabs,
            interrupt=self.confirmation.pending,
            actions=(ui.action(tr(t"moderation-refresh = Refresh"), self._refresh),),
        )


_WAITING = {
    "submissions": ("submissions", "attention", "corrections"),
    "reports": ("reports", "versions", "claims"),
}


def _questions(item: ReviewItem) -> Text:
    """What staff should decide about a build, one question per line."""
    build = item.build
    size = build.pictured_size
    notes = [Text(t"{truncate_display_text(asked.question, 300)}") for asked in item.questions]
    if review_notes := build.extra_info.get("inference_review_notes"):
        notes.append(Text(t"{truncate_display_text(review_notes[0], 300)}"))
    if size.volume_conflict:
        reported, calculated = size.reported_volume, size.calculated_volume
        notes.append(tr(t"moderation-volume = {reported} blocks reported, {calculated} from dimensions"))
    if isinstance(build, Door) and build.scaling is not None:
        notes.extend(NEEDS[need] for need in MissingDoorFact.of(build.scaling))
    if item.matches:
        ids = ", ".join(f"#{key}" for key in item.matches[:4])
        notes.append(tr(t"moderation-match = Possible match with {ids}"))
    return Text.join("\n", notes)


class MergePreview(Screen[None, Any, RedstoneSquid]):
    """Compare two builds and merge one into the other.

    Opened from the review inbox, it closes once answered. From `/merge` it stays to show the outcome.
    """

    initial_pair: DuplicatePair

    policy = ResponseSpec(audience="personal", timeout=300)
    pair: DuplicatePair = ui.state(opaque=True)
    done: bool = ui.state(False)
    cancelled: bool = ui.state(False)

    @override
    def setup(self) -> None:
        self.pair = self.initial_pair

    @router.route("/review/{duplicate}/into/{keep}")
    @classmethod
    async def open(cls, request: AppRequest, keep: int, duplicate: int) -> Self:
        return await cls.load(request, keep, duplicate)

    @classmethod
    async def load(cls, request: AppRequest, keep: int, duplicate: int) -> Self:
        await enforce(request, BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_REJECT)
        actor = await request.client.actors.resolve(request, refresh=True)
        return cls(await request.client.application_for(actor).build_moderation.preview(keep, duplicate))

    async def _swap(self, _event: ui.PressEvent[AppRequest]) -> None:
        self.pair = DuplicatePair(self.pair.duplicate, self.pair.keep)

    async def _cancel(self, event: PressEvent[RedstoneSquid]) -> None:
        if self.parent is not None:
            self.cancel(event)
        else:
            self.cancelled = True

    @override
    def resume_at(self) -> RouteRef | None:
        return None if self.done or self.cancelled else self.opened_from

    async def _merge(self, event: PressEvent[RedstoneSquid]) -> None:
        request = event.context
        await ensure_account(request)
        actor = await request.client.actors.resolve(request, refresh=True)
        await request.client.open(invocation_context().with_actor(actor)).build_moderation.merge(self.pair)
        if self.parent is not None:
            self.complete(event, None)
        else:
            self.done = True

    @staticmethod
    def _summary(build: Build, heading: Text) -> Node:
        labels = [truncate_display_text(build_label(build).resolve(), 180)]
        if subtitle := build_subtitle(build):
            labels.append(truncate_display_text(subtitle.resolve(), 180))
        if build.credits:
            labels.append(truncate_display_text(", ".join(c.name for c in build.credits), 450))
        return ui.stack(ui.heading(heading, level=3), ui.paragraph("\n".join(labels)))

    @override
    def render(self) -> tuple[Node, ...]:
        keep, duplicate = self.pair.keep.id, self.pair.duplicate.id
        if self.cancelled:
            return (ui.note(tr(t"moderation-cancelled = Merge cancelled.")),)
        view = ui.action(
            tr(t"moderation-inspect = Open #{keep}"),
            BuildBrowseScreen.open_detail.bind(build_id=keep),
        )
        if self.done:
            return (
                ui.status(tr(t"moderation-merged = Merged #{duplicate} into #{keep}."), tone=ui.Tone.SUCCESS),
                ui.action_row(view),
            )
        return (
            ui.heading(tr(t"moderation-pair = Compare builds")),
            self._summary(self.pair.keep, tr(t"moderation-keep = Keep #{keep}")),
            self._summary(self.pair.duplicate, tr(t"moderation-remove = Withdraw #{duplicate}")),
            ui.action_row(
                view,
                ui.action(
                    tr(t"moderation-duplicate-open = Open #{duplicate}"),
                    BuildBrowseScreen.open_detail.bind(build_id=duplicate),
                ),
            ),
            ui.note(
                tr(
                    t"moderation-warning = Copies credits to #{keep}, including creator edit access. Files and history stay on each build."
                )
            ),
            ui.action_row(
                ui.action(tr(t"moderation-confirm = Merge into #{keep}"), self._merge, tone=ui.Tone.DANGER),
                ui.action(tr(t"moderation-swap = Swap builds"), self._swap),
                ui.action(tr(t"moderation-cancel = Cancel"), self._cancel),
            ),
        )


class Moderation(Cog[RedstoneSquid]):
    @sd.command(
        name=tr(t"command-review-name = review"),
        description=tr(t"command-review-help = Review submissions, reports, cleanup and tags"),
        defer="private",
    )
    async def review(self, request: Request[Self, RedstoneSquid]) -> CommandResult:
        return await ReviewInbox.open(request)

    @sd.command(
        name=tr(t"command-merge-name = merge"),
        description=tr(t"command-merge-help = Compare published builds before merging a duplicate"),
        defer="private",
        options={
            "keep": Option(
                name=tr(t"command-merge-keep = keep"), description=tr(t"command-merge-keep-help = Build ID to keep")
            ),
            "duplicate": Option(
                name=tr(t"command-merge-duplicate = duplicate"),
                description=tr(t"command-merge-duplicate-help = Build ID to withdraw"),
            ),
        },
    )
    async def merge(self, request: Request[Self, RedstoneSquid], keep: int, duplicate: int) -> CommandResult:
        return await MergePreview.open(request, keep=keep, duplicate=duplicate)


async def setup(bot: RedstoneSquid) -> None:
    await bot.add_cog(Moderation(bot))
    bot.ui_router.mount(__name__, ReviewInbox.open, MergePreview.open)


async def teardown(bot: RedstoneSquid) -> None:
    bot.ui_router.unmount(__name__)
