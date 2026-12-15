"""Private catalogue review and duplicate resolution."""

from functools import partial
from typing import Any, Self, override

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.actors import invocation_context
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.bot.catalogue.report_inbox import ReportInboxScreen
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.submission.ui.attachment_review import review_attachments
from squid.bot.submission.ui.controls import edit_build
from squid.bot.ui import CHROME, tr, truncate_display_text
from squid.bot.utils.permissions import Grants, enforce
from squid.core.builds.application.moderation import PAGE_SIZE, DuplicatePair, Inbox, Queue, ReviewItem
from squid.core.builds.models import Build
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_LIST,
)
from squid_i18n import Text
from squid_ui.ext.discord import ChoiceEvent, Cog, CommandResult, Option, PressEvent, Request, ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()
type Node = ui.LayoutNode[ComponentsV2Target, AppRequest]

QUEUES = {
    Queue.PENDING: tr(t"moderation-pending = Pending builds"),
    Queue.INCOMPLETE: tr(t"moderation-incomplete = Incomplete builds"),
    Queue.MEDIA: tr(t"moderation-media = Media issues"),
    Queue.CONFLICT: tr(t"moderation-conflict = Conflicting measurements"),
    Queue.DUPLICATE: tr(t"moderation-duplicate = Possible duplicates"),
}


def issues(item: ReviewItem) -> Text:
    build = item.build
    notes: list[Text] = []
    if item.no_evidence:
        notes.append(tr(t"moderation-evidence = No source, link or schematic"))
    if not build.credits:
        notes.append(tr(t"moderation-credit = Missing credits"))
    if build.catalogue_volume[0] is None:
        notes.append(tr(t"moderation-size = Unknown volume"))
    if build.volume_conflict:
        reported, calculated = build.reported_volume, build.calculated_volume
        notes.append(tr(t"moderation-volume = {reported} blocks reported, {calculated} from dimensions"))
    if item.mirror_failed:
        notes.append(tr(t"moderation-mirror = Image mirror failed"))
    if build.extra_info.get("attachment_failures"):
        notes.append(tr(t"moderation-attachments = Failed attachments"))
    if build.ai_generated:
        notes.append(tr(t"moderation-verify = Verify inferred details"))
    if item.matches:
        ids = ", ".join(f"#{key}" for key in item.matches[:4])
        notes.append(tr(t"moderation-match = Possible match with {ids}"))
    if build.submission_time:
        notes.insert(
            0, Text(t"{ui.timestamp(build.submission_time.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)}")
        )
    return Text.join(" · ", notes)


class ReviewInbox(Screen[None, Any, RedstoneSquid]):
    policy = ResponseSpec(audience="personal", timeout=900)
    inbox: Inbox = ui.state(opaque=True)

    def __init__(self, inbox: Inbox, grants: Grants):
        self.inbox = inbox
        self.grants = grants

    @router.route("/review")
    @classmethod
    async def open(cls, request: AppRequest) -> Self:
        grants = await Grants.load(
            request, BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_REJECT, BUILD_SUBMISSION_VIEW_PENDING, REPORT_LIST
        )
        category = Queue.PENDING if BUILD_SUBMISSION_VIEW_PENDING in grants else Queue.INCOMPLETE
        actor = await request.client.actors.resolve(request)
        return cls(await request.client.application_for(actor).build_moderation.inbox(category), grants)

    async def _change(self, event: ChoiceEvent[RedstoneSquid]) -> None:
        actor = await event.context.client.actors.resolve(event.context, refresh=True)
        self.inbox = await event.context.client.application_for(actor).build_moderation.inbox(Queue(event.selected[0]))

    async def _move(self, step: int, event: PressEvent[RedstoneSquid]) -> None:
        actor = await event.context.client.actors.resolve(event.context, refresh=True)
        self.inbox = await event.context.client.application_for(actor).build_moderation.inbox(
            self.inbox.category, self.inbox.offset + step * PAGE_SIZE
        )

    @override
    def render(self) -> tuple[Node, ...]:
        inbox = self.inbox
        options = [
            q
            for q in Queue
            if (BUILD_SUBMISSION_VIEW_PENDING if q == Queue.PENDING else BUILD_SUBMISSION_EDIT) in self.grants
        ]
        nodes: list[Node] = [ui.heading(Text(t"{QUEUES[inbox.category]} · {inbox.total}"))]
        if len(options) > 1:
            nodes.append(
                ui.choices(
                    *(ui.choice(QUEUES[q], key=q.value) for q in options),
                    selection=(inbox.category.value,),
                    key="queue",
                    on_change=self._change,
                )
            )
        for item in inbox.items:
            build = item.build
            key = build.id
            label = truncate_display_text(build_label(build).resolve(), 155)
            subtitle = build_subtitle(build)
            if subtitle:
                label += "\n" + truncate_display_text(subtitle.resolve(), 165)
            nodes.append(ui.paragraph(f"#{key} · {label}"))
            nodes.append(ui.note(issues(item)))
            can_edit = BUILD_SUBMISSION_EDIT in self.grants and inbox.category != Queue.DUPLICATE
            nodes.append(
                ui.action_row(
                    ui.routed_action(
                        tr(t"moderation-open = Review")
                        if inbox.category == Queue.PENDING
                        else tr(t"moderation-view = Open build"),
                        BuildBrowseScreen.open_detail.custom_id(build_id=key),
                        key=f"view-{key}",
                    ),
                    can_edit
                    and ui.routed_action(
                        tr(t"moderation-edit = Edit"), edit_build.custom_id(build_id=key), key=f"edit-{key}"
                    ),
                    can_edit
                    and bool(build.extra_info.get("attachment_failures"))
                    and ui.routed_action(
                        tr(t"moderation-media-fix = Fix attachments"),
                        review_attachments.custom_id(build_id=key),
                        key=f"files-{key}",
                    ),
                    *(
                        ui.routed_action(
                            tr(t"moderation-compare = Compare #{other}"),
                            MergePreview.open.custom_id(keep=other, duplicate=key),
                            key=f"compare-{key}-{other}",
                        )
                        for other in item.matches[:2]
                        if inbox.category == Queue.DUPLICATE and BUILD_SUBMISSION_REJECT in self.grants
                    ),
                )
            )
        if not inbox.items:
            nodes.append(ui.note(tr(t"moderation-empty = Nothing to review here.")))
        paging = inbox.total > PAGE_SIZE
        nodes.append(
            ui.action_row(
                paging
                and ui.action(CHROME.previous, partial(self._move, -1), key="previous", available=inbox.offset > 0),
                paging
                and ui.action(
                    CHROME.next, partial(self._move, 1), key="next", available=inbox.offset + PAGE_SIZE < inbox.total
                ),
                ui.action(tr(t"moderation-refresh = Refresh"), partial(self._move, 0), key="refresh"),
                REPORT_LIST in self.grants
                and ui.routed_action(
                    tr(t"moderation-reports = Reports"), ReportInboxScreen.open.custom_id(), key="reports"
                ),
            )
        )
        return tuple(nodes)


class MergePreview(Screen[None, Any, RedstoneSquid]):
    policy = ResponseSpec(audience="personal", timeout=300)
    pair: DuplicatePair = ui.state(opaque=True)
    done: bool = ui.state(False)
    cancelled: bool = ui.state(False)

    def __init__(self, pair: DuplicatePair):
        self.pair = pair

    @router.route("/review/{duplicate}/into/{keep}")
    @classmethod
    async def open(cls, request: AppRequest, keep: int, duplicate: int) -> Self:
        await enforce(request, BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_REJECT)
        actor = await request.client.actors.resolve(request, refresh=True)
        return cls(await request.client.application_for(actor).build_moderation.preview(keep, duplicate))

    async def _swap(self, _event: ui.PressEvent[AppRequest]) -> None:
        self.pair = DuplicatePair(self.pair.duplicate, self.pair.keep)

    async def _cancel(self, _event: ui.PressEvent[AppRequest]) -> None:
        self.cancelled = True

    async def _merge(self, event: PressEvent[RedstoneSquid]) -> None:
        request = event.context
        await ensure_account(request)
        actor = await request.client.actors.resolve(request, refresh=True)
        await request.client.open(invocation_context().with_actor(actor)).build_moderation.merge(self.pair)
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
        view = ui.routed_action(
            tr(t"moderation-inspect = Open #{keep}"),
            BuildBrowseScreen.open_detail.custom_id(build_id=keep),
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
                ui.routed_action(
                    tr(t"moderation-duplicate-open = Open #{duplicate}"),
                    BuildBrowseScreen.open_detail.custom_id(build_id=duplicate),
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
