"""Private catalogue review and duplicate resolution."""

from functools import partial
from typing import Any, Self, override

import squid_ui as ui
import squid_ui.ext.discord as sd
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.actors import invocation_context
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.bot.catalogue.report_inbox import ReportInboxScreen
from squid.bot.frame import ScreenFrame
from squid.bot.routes import AppContent, AppRequest, AppRoutes
from squid.bot.submission.ui.attachment_review import original_preview, review_attachments
from squid.bot.submission.ui.controls import edit_build
from squid.bot.submission.ui.saved_drafts import SavedDraftsScreen
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants, enforce
from squid.core.builds.application.moderation import PAGE_SIZE, BuildModeration, DuplicatePair, Inbox, Queue, ReviewItem
from squid.core.builds.domain.door_needs import DoorNeed
from squid.core.builds.models import Build, Door
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_LIST,
)
from squid_i18n import Text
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

QUEUES = {
    Queue.PENDING: tr(t"moderation-pending = Pending builds"),
    Queue.INCOMPLETE: tr(t"moderation-incomplete = Incomplete builds"),
    Queue.NOTES: tr(t"moderation-notes = Inference notes"),
    Queue.MEDIA: tr(t"moderation-media = Media issues"),
    Queue.CONFLICT: tr(t"moderation-conflict = Conflicting measurements"),
    Queue.DUPLICATE: tr(t"moderation-duplicate = Possible duplicates"),
}

NEEDS = {
    DoorNeed.TILE: tr(t"moderation-tile = Unknown tile size"),
    DoorNeed.OPENING: tr(t"moderation-opening = No usable opening formula"),
    DoorNeed.VOLUME: tr(t"moderation-size = Unknown volume"),
    DoorNeed.LIMITS: tr(t"moderation-limits = Unknown size limits"),
}


def issues(item: ReviewItem) -> Text:
    build = item.build
    size = build.pictured_size
    notes: list[Text] = []
    if item.no_evidence:
        notes.append(tr(t"moderation-evidence = No source, link or schematic"))
    if not build.credits:
        notes.append(tr(t"moderation-credit = Missing credits"))
    if isinstance(build, Door) and build.scaling is not None:
        notes.extend(NEEDS[need] for need in DoorNeed.of(build.scaling))
    elif build.lacks_size:
        notes.append(NEEDS[DoorNeed.VOLUME])
    if size.volume_conflict:
        reported, calculated = size.reported_volume, size.calculated_volume
        notes.append(tr(t"moderation-volume = {reported} blocks reported, {calculated} from dimensions"))
    if item.mirror_failed:
        notes.append(tr(t"moderation-mirror = Image mirror failed"))
    if build.extra_info.get("attachment_failures"):
        notes.append(tr(t"moderation-attachments = Failed attachments"))
    if review_notes := build.extra_info.get("inference_review_notes"):
        notes.append(Text(t"{truncate_display_text(review_notes[0], 150)}"))
    elif build.ai_generated:
        notes.append(tr(t"moderation-verify = Verify inferred details"))
    if item.matches:
        ids = ", ".join(f"#{key}" for key in item.matches[:4])
        notes.append(tr(t"moderation-match = Possible match with {ids}"))
    if build.submission_time:
        notes.insert(
            0, Text(t"{ui.timestamp(build.submission_time.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)}")
        )
    return Text.join(" · ", notes)


class _QueueSource(ui.sources.OffsetSource[ReviewItem]):
    def __init__(self, moderation: BuildModeration, category: Queue) -> None:
        self._moderation = moderation
        self._category = category
        self.previews: dict[int, ui.assets.Asset] = {}

    @override
    async def read(self, offset: int, limit: int) -> ui.sources.Slice[ReviewItem]:
        inbox = await self._moderation.inbox(self._category, offset)
        if self._category == Queue.MEDIA:
            previews = {}
            for item in inbox.items:
                failures = item.build.extra_info.get("attachment_failures", [])
                if failures and (asset := await original_preview(failures[0], limit=2 * 1024 * 1024)):
                    previews[item.build.id] = asset
            self.previews = previews
        return ui.sources.Slice(inbox.items, inbox.total)


class ReviewInbox(Screen[None, Any, RedstoneSquid]):
    """One tab for each review queue the viewer may see, starting from the inbox they opened."""

    policy = ResponseSpec(audience="personal", timeout=900)

    def __init__(self, moderation: BuildModeration, first: Inbox, grants: Grants, site: str | None = None):
        self.site = site
        self.grants = grants
        self.media = _QueueSource(moderation, Queue.MEDIA)
        self.queues = {
            queue: widgets.BrowseSession[ReviewItem](
                self.media if queue == Queue.MEDIA else _QueueSource(moderation, queue),
                identity=lambda item: str(item.build.id),
                pagination=ui.pages.auto(size=PAGE_SIZE),
                initial=ui.sources.Batch(
                    ui.sources.Position(offset=0),
                    first.items,
                    next=ui.sources.Position(offset=PAGE_SIZE) if first.total > PAGE_SIZE else None,
                    item_count=first.total,
                )
                if queue == first.category
                else None,
            )
            for queue in Queue
            if (BUILD_SUBMISSION_VIEW_PENDING if queue == Queue.PENDING else BUILD_SUBMISSION_EDIT) in grants
        }
        self.tabs = widgets.Tabs[Any, AppRequest](
            (widgets.Tab(queue.value, QUEUES[queue], partial(self._queue, queue)) for queue in self.queues),
            key="queue",
            initial=first.category.value,
        )

    @router.route("/review")
    @classmethod
    async def open(cls, request: AppRequest) -> Self:
        grants = await Grants.load(
            request, BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_REJECT, BUILD_SUBMISSION_VIEW_PENDING, REPORT_LIST
        )
        category = Queue.PENDING if BUILD_SUBMISSION_VIEW_PENDING in grants else Queue.INCOMPLETE
        actor = await request.client.actors.resolve(request)
        moderation = request.client.application_for(actor).build_moderation
        return cls(moderation, await moderation.inbox(category), grants, request.client.notification_site_url)

    async def _refresh(self, _event: PressEvent[RedstoneSquid]) -> None:
        self.queues[Queue(self.tabs.machine_state.selected)].refresh()

    async def _compare(self, keep: int, duplicate: int, event: PressEvent[RedstoneSquid]) -> None:
        async def merged(_event: ScreenResultEvent[None]) -> None:
            self.queues[Queue.DUPLICATE].refresh()

        await self.open_child(event, await MergePreview.load(event.context, keep, duplicate), on_result=merged)

    def _queue(self, queue: Queue) -> AppContent:
        controls = self.queues[queue].controls(key=f"{queue.value}-pages")
        return (
            controls.paginated(
                *(ui.stack(*self._item(queue, item)) for item in controls.items),
                key=f"{queue.value}-items",
                empty=ui.note(tr(t"moderation-empty = Nothing to review here.")),
            ),
            *controls.footer(),
            *controls.feedback(),
        )

    def _item(self, queue: Queue, item: ReviewItem) -> tuple[Node, ...]:
        build = item.build
        key = build.id
        label = truncate_display_text(build_label(build).resolve(), 155)
        subtitle = build_subtitle(build)
        if subtitle:
            label += "\n" + truncate_display_text(subtitle.resolve(), 165)
        can_edit = BUILD_SUBMISSION_EDIT in self.grants and queue != Queue.DUPLICATE
        preview = self.media.previews.get(key) if queue == Queue.MEDIA else None
        return (
            ui.paragraph(f"#{key} · {label}"),
            ui.note(issues(item)),
            *((ui.media(preview, key=f"preview-{key}"),) if preview else ()),
            ui.action_row(
                ui.action(
                    tr(t"moderation-open = Review") if queue == Queue.PENDING else tr(t"moderation-view = Open build"),
                    BuildBrowseScreen.open_detail.bind(build_id=key),
                    key=f"view-{key}",
                ),
                can_edit and ui.action(tr(t"moderation-edit = Edit"), edit_build.bind(build_id=key), key=f"edit-{key}"),
                can_edit
                and self.site is not None
                and (queue in {Queue.NOTES, Queue.CONFLICT} or bool(build.extra_info.get("attachment_failures")))
                and ui.link(
                    tr(t"moderation-web = Review on web"),
                    f"{self.site}/review?tab=issues&build={key}",
                    key=f"web-{key}",
                ),
                can_edit
                and bool(build.extra_info.get("attachment_failures"))
                and ui.action(
                    tr(t"moderation-media-fix = Fix attachments"),
                    review_attachments.bind(build_id=key),
                    key=f"files-{key}",
                ),
                *(
                    ui.action(
                        tr(t"moderation-compare = Compare #{other}"),
                        partial(self._compare, other, key),
                        key=f"compare-{key}-{other}",
                    )
                    for other in item.matches[:2]
                    if queue == Queue.DUPLICATE and BUILD_SUBMISSION_REJECT in self.grants
                ),
            ),
        )

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        return ScreenFrame(
            body=self.tabs,
            actions=(
                ui.action(tr(t"moderation-refresh = Refresh"), self._refresh, key="refresh"),
                REPORT_LIST in self.grants
                and ui.action(tr(t"moderation-reports = Reports"), ReportInboxScreen.open.bind(), key="reports"),
                BUILD_SUBMISSION_EDIT in self.grants
                and ui.action(
                    tr(t"moderation-drafts = Drafts to correct"),
                    SavedDraftsScreen.open.bind(inbox=True),
                    key="drafts",
                ),
            ),
        )


class MergePreview(Screen[None, Any, RedstoneSquid]):
    """Compare two builds and merge one into the other.

    Opened from the review inbox, it closes once answered. From `/merge` it stays to show the outcome.
    """

    policy = ResponseSpec(audience="personal", timeout=300)
    pair: DuplicatePair = ui.state(opaque=True)
    done: bool = ui.state(False)
    cancelled: bool = ui.state(False)

    def __init__(self, pair: DuplicatePair):
        self.pair = pair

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
            key="inspect",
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
                    key="inspect-duplicate",
                ),
            ),
            ui.note(
                tr(
                    t"moderation-warning = Copies credits to #{keep}, including creator edit access. Files and history stay on each build."
                )
            ),
            ui.action_row(
                ui.action(
                    tr(t"moderation-confirm = Merge into #{keep}"), self._merge, tone=ui.Tone.DANGER, key="merge"
                ),
                ui.action(tr(t"moderation-swap = Swap builds"), self._swap, key="swap"),
                ui.action(tr(t"moderation-cancel = Cancel"), self._cancel, key="cancel"),
            ),
        )


class Moderation(Cog[RedstoneSquid]):
    @sd.command(
        name=tr(t"command-review-name = review"),
        description=tr(t"command-review-help = Review pending builds and catalogue issues"),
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
