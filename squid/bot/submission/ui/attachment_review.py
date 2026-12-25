"""Private moderation of attachment warnings on saved builds."""

import asyncio
import io
import logging
import os
from dataclasses import replace
from functools import partial
from typing import Literal, Self, override

import discord

import squid_ui as ui
from squid.bot.catalogue.build_label import build_reference
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.attachment_display import attachment_issue_line
from squid.bot.ui import tr
from squid.bot.utils.permissions import allows
from squid.config import attachment_review_archive_root
from squid.core.builds.archive import preview_type, retained_bytes
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import AttachmentFailureInfo
from squid.core.builds.models import Build
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_EDIT
from squid_ui.ext.discord import PressEvent, Request, ResponseSpec, Screen, ScreenNode
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()

logger = logging.getLogger(__name__)


def warn_if_attachment_archive_unavailable() -> None:
    """Check archive access at startup without scanning the retained files."""
    root = attachment_review_archive_root()
    try:
        with (root / "retained-files.jsonl").open("rb") as manifest:
            manifest.read(1)
        with os.scandir(root / "retained-files") as files:
            next(files, None)
    except OSError as error:
        logger.warning(
            "Attachment review archive unavailable at %s: %s. "
            "Preview requires the archive. Set ATTACHMENT_REVIEW_ARCHIVE "
            "and include deploy/compose.attachment-review.yml when deploying with Compose.",
            root,
            error,
        )


async def original_preview(item: AttachmentFailureInfo, *, limit: int) -> ui.assets.Asset | None:
    filename = item["filename"]
    if not (kind := preview_type(filename)):
        return None
    try:
        data = await asyncio.to_thread(retained_bytes, item["attachment_id"], filename, limit=limit)
    except OSError, ValueError, KeyError, TypeError:
        return None
    return ui.file(data, filename=f"{item['attachment_id']}.{filename.rsplit('.', 1)[-1]}", media_type=kind)


class AttachmentReview(Screen[None]):
    policy = ResponseSpec(audience="personal", timeout=900)
    build: Build | None = ui.state(None, opaque=True)
    preview: ui.assets.Asset | None = ui.state(None, opaque=True)
    index: int = ui.state(0)

    def __init__(self, request: AppRequest) -> None:
        self.request = request

    @classmethod
    async def open(cls, request: AppRequest, build_id: int) -> Self:
        if not await allows(request, BUILD_SUBMISSION_EDIT):
            msg = tr(t"attachment-review-permission = Build edit permission is required.")
            raise ScreenUnavailable(msg)
        screen = cls(request)
        screen.build = await request.client.current_application().builds.get(build_id)
        if screen.build is None or screen.build.submission_status is not BuildStatus.APPROVED:
            msg = tr(t"attachment-review-unavailable = This build is unavailable for attachment review.")
            raise ScreenUnavailable(msg)
        await screen._load_preview()
        return screen

    async def _load_preview(self) -> None:
        self.preview = None
        failures = self.build.extra_info.get("attachment_failures", []) if self.build else []
        if not failures:
            return
        item = failures[self.index]
        self.preview = await original_preview(item, limit=10 * 1024 * 1024)

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, Request]:
        build = self.build
        if build is None:
            review = self.mention("review")
            return (
                ui.note(
                    tr(t"attachment-review-end-review = End of the attachment queue. Open {review} to start again.")
                ),
            )
        failures = build.extra_info.get("attachment_failures", [])
        build_id = build.id
        label = build_reference(build)
        nodes: list[ScreenNode] = [
            ui.heading(tr(t"attachment-review-heading = Attachment review · #{build_id!s} {label}"))
        ]
        if failures:
            item = failures[self.index]
            issue = attachment_issue_line(item)
            nodes.append(ui.paragraph(f"{self.index + 1}/{len(failures)} · {issue}").truncate())
            if self.preview:
                nodes.append(ui.media(self.preview, key="original"))
            links = []
            for message in build.source_messages:
                if message.guild_id and message.link:
                    message_id = message.id
                    links.append(
                        ui.link(
                            tr(t"attachment-review-source = Source {message_id!s}"),
                            message.link,
                            key=f"source-{message_id}",
                        )
                    )
            if links:
                nodes.append(ui.actions(*links, key="sources", overflow="menu"))
            nodes.append(
                ui.actions(
                    ui.action(
                        tr(t"attachment-review-preview = Preview original"),
                        partial(self._review, build, self.index, "preview", ""),
                        key="preview",
                    ),
                    ui.form_trigger(
                        tr(t"attachment-review-exclude = Exclude from this build"),
                        ExcludeAttachment(self, build, self.index),
                        key="exclude",
                    ),
                    ui.action(
                        tr(t"attachment-review-other = Other candidate"),
                        partial(self._candidate, item["attachment_id"]),
                        key="candidate",
                    ),
                    len(failures) > 1
                    and ui.action(tr(t"attachment-review-next-item = Next attachment"), self._advance, key="advance"),
                    key="review-actions",
                    overflow="menu",
                )
            )
        else:
            nodes.append(ui.note(tr(t"attachment-review-complete = All attachments on this build have been reviewed.")))
        decisions = build.extra_info.get("attachment_resolutions", [])
        if decisions:
            last = decisions[-1]
            decision = attachment_issue_line(last["issue"], resolution=last["reason"])
            nodes.extend(
                (
                    ui.note(tr(t"attachment-review-last-decision = Last decision · {decision}")),
                    ui.actions(
                        ui.action(
                            tr(t"attachment-review-reopen = Reopen last decision"),
                            partial(self._review, build, -1, "reopen", ""),
                            key="reopen",
                        ),
                        key="history",
                        overflow="menu",
                    ),
                )
            )
        nodes.append(
            ui.actions(
                ui.action(tr(t"attachment-review-next-build = Next build"), self._next, key="next"),
                key="queue",
                overflow="menu",
            )
        )
        return nodes

    async def _candidate(self, attachment_id: str, event: PressEvent) -> None:
        if not await allows(self.request, BUILD_SUBMISSION_EDIT):
            await event.notice(tr(t"attachment-review-permission = Build edit permission is required."))
            return
        assert self.build and self.build.id
        builds = self.request.client.current_application().builds
        ids: set[int] = set()
        for message in self.build.source_messages:
            ids.update(await builds.list_ids_for_source_message(message.id))
        current = self.build.id
        ids.discard(current)
        for identity in sorted(ids, key=lambda value: (value < current, value)):
            candidate = await builds.get(identity)
            if candidate and candidate.submission_status is BuildStatus.APPROVED:
                for index, issue in enumerate(candidate.extra_info.get("attachment_failures", [])):
                    if issue["attachment_id"] == attachment_id:
                        self.build = candidate
                        self.index = index
                        await self._load_preview()
                        return
        await event.notice(
            tr(
                t"attachment-review-no-other = No other approved build from these messages has this attachment awaiting review."
            )
        )

    async def _advance(self, event: ui.ActionEventView) -> None:
        assert self.build is not None
        assert "attachment_failures" in self.build.extra_info
        self.index = (self.index + 1) % len(self.build.extra_info["attachment_failures"])
        await self._load_preview()

    async def _next(self, event: ui.PressEvent) -> None:
        if not await allows(self.request, BUILD_SUBMISSION_EDIT):
            await event.notice(tr(t"attachment-review-permission = Build edit permission is required."))
            return
        builds = self.request.client.current_application().builds
        identity = await builds.next_attachment_review(self.build.id or 0 if self.build else 0)
        self.build = await builds.get(identity) if identity else None
        self.index = 0
        await self._load_preview()

    async def _review(
        self,
        shown: Build,
        index: int,
        action: Literal["preview", "exclude", "reopen"],
        reason: str,
        event: ui.ActionEvent[Request],
    ) -> None:
        request = self.request
        if not await allows(request, BUILD_SUBMISSION_EDIT):
            await event.notice(tr(t"attachment-review-permission = Build edit permission is required."))
            return
        builds = request.client.current_application().builds
        assert shown.id is not None
        build = await builds.get(shown.id)
        if build is None or build.submission_status is not BuildStatus.APPROVED or shown.revision != build.revision:
            await event.notice(tr(t"attachment-review-changed = This build changed. Reopen attachment review."))
            return
        failures = build.extra_info.get("attachment_failures", [])
        if action == "preview":
            item = failures[index]
            try:
                data = await asyncio.to_thread(retained_bytes, item["attachment_id"], item["filename"])
            except (OSError, ValueError, KeyError, TypeError) as error:
                logger.warning(
                    "Attachment preview failed for build %s, attachment %s: %s",
                    build.id,
                    item["attachment_id"],
                    error,
                )
                await event.notice(
                    tr(
                        t"attachment-review-original-missing = The verified original is unavailable. Check the source messages or review archive."
                    )
                )
                return
            interaction = event.context.interaction
            assert interaction is not None
            if len(data) > interaction.filesize_limit:
                await event.notice(
                    tr(
                        t"attachment-review-original-too-large = This original is too large to send on Discord. Open its source message or the review archive."
                    )
                )
                return
            await event.acknowledge()
            await interaction.followup.send(
                file=discord.File(io.BytesIO(data), filename=item["filename"]), ephemeral=True
            )
            return

        info = build.extra_info.copy()
        decisions = list(info.get("attachment_resolutions", []))
        spec = build.spec()
        if action == "reopen":
            last = decisions.pop()
            info["attachment_failures"] = [*failures, last["issue"]]
            if last["added_url"]:
                spec = replace(
                    spec,
                    links=tuple(
                        link
                        for link in spec.links
                        if link.url != last["added_url"] or link.media_type not in {"image", "video"}
                    ),
                )
        else:
            info["attachment_failures"] = failures[:index] + failures[index + 1 :]
            decisions.append({"issue": failures[index], "reason": reason, "added_url": None})
        info["attachment_resolutions"] = decisions
        actor = await request.client.actors.resolve(request, refresh=True)
        self.build = await request.client.application_for(actor).builds.apply_edit(
            shown.id,
            spec,
            extra_info=info,
            expected_revision=shown.revision,
            source="attachment_review_" + action,
        )
        self.index = 0
        await self._load_preview()
        await request.client.refresh_posts("build", str(self.build.id))


class ExcludeAttachment(ui.forms.Form[Request]):
    title = tr(t"attachment-review-form = Exclude attachment")
    reason = ui.forms.TextAreaField(
        label=tr(t"attachment-review-reason = Why does this file belong elsewhere?"), required=True, maximum=400
    )

    def __init__(self, panel: AttachmentReview, build: Build, index: int) -> None:
        super().__init__()
        self.panel = panel
        self.build = build
        self.index = index

    @override
    async def on_submit(self, event: ui.SubmitEvent[Request]) -> None:
        await self.panel._review(self.build, self.index, "exclude", self.reason or "", event)


@router.route("/builds/{build_id}/attachments")
async def review_attachments(request: AppRequest, build_id: int) -> AttachmentReview:
    return await AttachmentReview.open(request, build_id)
