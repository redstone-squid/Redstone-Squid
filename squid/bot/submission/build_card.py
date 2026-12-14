"""Compose build cards for browsing, editing, and publication in Discord.

render_build_card resolves media and the schematic summary before composing, for
posts. Interactive screens place a BuildCard, which shows the text first. Callers
own destination selection and wrap the card with their controls or message payload.
"""

import logging
import mimetypes
from collections.abc import Callable, Iterator, Sequence
from itertools import batched
from typing import TYPE_CHECKING, Self, override
from urllib.parse import urlsplit

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.build_label import build_label
from squid.bot.catalogue.schematics.presentation import schematic_caption
from squid.bot.submission.attachment_display import attachment_issue_line
from squid.bot.submission.ui.attachment_review import review_attachments
from squid.bot.submission.ui.compatibility import summary as compatibility_summary
from squid.bot.submission.ui.source_preview import preview_build_source
from squid.bot.ui import (
    truncate_display_text,
    user_inline_text,
    user_markdown_paragraph,
)
from squid.bot.utils.web import MediaPreviewClient
from squid.core.builds.application.durations import TimeUnit
from squid.core.builds.application.ports import BuildSchematicSummary, BuildSchematicSummaryProvider
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import AttachmentFailureInfo, SchematicDuplicateInfo
from squid.core.builds.models import Build, Door
from squid.core.i18n import tr
from squid.core.media.application.build_media import PublishedBuildMedia
from squid.core.observability import add_counter
from squid.core.tags.domain import TagModerationStatus, TagSemanticKind
from squid.core.vocabulary import TIMING_LABELS
from squid_i18n import Text, md_tr
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

logger = logging.getLogger(__name__)

type CardRenderer = Callable[[Build], sl.LayoutNode[ComponentsV2Target, sd.Request]]
"""Draw a build's card for an interactive screen."""

PENDING = sl.Role("build.pending", base=sl.Tone.WARNING, marker="⏳ ")
APPROVED = sl.Role("build.approved", base=sl.Tone.SUCCESS)
REJECTED = sl.Role("build.rejected", base=sl.Tone.DANGER)

_SPONSOR_CREDIT_MAX_CHARACTERS = 255
_SPONSOR_WEBSITE_MAX_CHARACTERS = 512
_EVIDENCE_FIELD_MAX_CHARACTERS = 1_000
_EVIDENCE_LINE_MAX_CHARACTERS = 240


def _compact_plain(value: str) -> str:
    return " ".join(value.split())


def _duplicate_summary(duplicates: Sequence[SchematicDuplicateInfo]) -> str:
    labels = {
        "identical": tr(t"build-card-duplicate-identical = byte-identical file"),
        "structural-match": tr(t"build-card-duplicate-structural-match = same structure, moved or rotated"),
        "near": tr(t"build-card-duplicate-near = near structural match"),
    }
    lines: list[str] = []
    for candidate in duplicates[:5]:
        build_id = candidate["build_id"]
        title = truncate_display_text(_compact_plain(candidate.get("title") or f"Build #{build_id}"), 100)
        sources = candidate.get("source_attachments", [])
        filenames = [truncate_display_text(_compact_plain(source["filename"]), 70) for source in sources[:2]]
        extra = len(sources) - 2
        omitted = " " + tr(t"build-card-extra-source = and {extra} more").resolve() if extra > 0 else ""
        filenames_text = ", ".join(filenames) + omitted
        source = " · " + tr(t"build-card-duplicate-source = from {filenames_text}").resolve() if filenames else ""
        lines.append(
            truncate_display_text(
                f"{title} (#{build_id}) — {labels[candidate['tier']].resolve()}{source}",
                _EVIDENCE_LINE_MAX_CHARACTERS,
            )
        )
    if len(duplicates) > 5:
        count = len(duplicates) - 5
        lines.append(tr(t"build-card-evidence-omitted = …and {count} more").resolve())
    return truncate_display_text("\n".join(lines), _EVIDENCE_FIELD_MAX_CHARACTERS)


def _attachment_failure_summary(failures: Sequence[AttachmentFailureInfo]) -> str:
    lines = [
        truncate_display_text(
            attachment_issue_line(failure),
            _EVIDENCE_LINE_MAX_CHARACTERS,
        )
        for failure in failures[:4]
    ]
    if len(failures) > 4:
        count = len(failures) - 4
        lines.append(tr(t"build-card-evidence-omitted = …and {count} more").resolve())
    return truncate_display_text("\n".join(lines), _EVIDENCE_FIELD_MAX_CHARACTERS)


def _status_tone(status: BuildStatus | None, *, build_id: int | None) -> sl.Tone | sl.Role:
    """Return an exhaustive build-status accent, reporting invalid persisted state."""
    match status:
        case BuildStatus.PENDING:
            return PENDING
        case BuildStatus.APPROVED:
            return APPROVED
        case BuildStatus.REJECTED:
            return REJECTED
        case _:
            raw_status = status.name if isinstance(status, BuildStatus) else str(status)
            logger.error(
                "Build %s has no valid submission status",
                build_id,
                extra={"squid.build.id": build_id, "squid.build.status": raw_status},
            )
            add_counter(
                "squid.build.invalid_submission_status",
                attributes={"squid.build.status": raw_status},
            )
            return sl.Tone.NEUTRAL


async def render_build_card(
    build: Build,
    media_previews: MediaPreviewClient,
    *,
    schematic_summaries: BuildSchematicSummaryProvider | None = None,
    published_media: PublishedBuildMedia | None = None,
) -> sl.LayoutNode[ComponentsV2Target, sd.Request]:
    """Resolve media and the public schematic summary before composing the card."""
    summary = None
    if (
        build.id is not None  # pyright: ignore[reportUnnecessaryComparison]
        and build.submission_status is BuildStatus.APPROVED
        and schematic_summaries is not None
    ):
        try:
            summary = await schematic_summaries.summary_for(build.id)
        except Exception:
            logger.warning("Could not read schematic measurements for build %s", build.id, exc_info=True)
    mirrored_sources: set[str] = set()
    attached_images: list[str] = []
    attached_videos: list[str] = []
    if published_media is not None and build.submission_status is BuildStatus.APPROVED:
        items = [item for item in await published_media.gallery(build) if item.source_url != item.url]
        attached_images = [item.url for item in items if item.kind == "image"]
        attached_videos = [item.url for item in items if item.kind == "video"]
        mirrored_sources = {item.source_url for item in items if item.source_url}
    thumbnail, media = await _get_media_urls(build, media_previews, attached_images, attached_videos, mirrored_sources)
    return build_card(build, thumbnail=thumbnail, media=media, schematic=summary)


class BuildCard(sl.Component[ComponentsV2Target, sd.Request]):
    """A build card that appears at once and gains its media and schematic summary when they load.

    Until they load, or if loading them fails, it shows the card without them.
    """

    def __init__(
        self,
        build: Build,
        media_previews: MediaPreviewClient,
        *,
        schematic_summaries: BuildSchematicSummaryProvider | None = None,
        published_media: PublishedBuildMedia | None = None,
    ) -> None:
        self.build = build
        text_only = build_card(build)
        resolved = _ResolvedBuildCard(
            build, media_previews, schematic_summaries=schematic_summaries, published_media=published_media
        )
        self._card = sl.ErrorBoundary(sl.Suspense(resolved, text_only), lambda _: text_only)

    @classmethod
    def for_invocation(cls, client: RedstoneSquid, build: Build) -> Self:
        """Draw the card with the media and schematic readers of the invocation drawing it."""
        application = client.current_application()
        return cls(
            build,
            client.media_previews,
            schematic_summaries=application.schematic_summaries,
            published_media=application.published_build_media,
        )

    @override
    def render(self) -> sl.ErrorBoundary[ComponentsV2Target, sd.Request]:
        return self._card


class _ResolvedBuildCard(sl.Component[ComponentsV2Target, sd.Request]):
    _node: sl.LayoutNode[ComponentsV2Target, sd.Request] | None = sl.state(None, opaque=True)

    def __init__(
        self,
        build: Build,
        media_previews: MediaPreviewClient,
        *,
        schematic_summaries: BuildSchematicSummaryProvider | None,
        published_media: PublishedBuildMedia | None,
    ) -> None:
        self.build = build
        self._media_previews = media_previews
        self._schematic_summaries = schematic_summaries
        self._published_media = published_media

    @override
    async def on_load(self) -> None:
        self._node = await render_build_card(
            self.build,
            self._media_previews,
            schematic_summaries=self._schematic_summaries,
            published_media=self._published_media,
        )

    @override
    def render(self) -> sl.LayoutNode[ComponentsV2Target, sd.Request]:
        assert self._node is not None
        return self._node


def build_card(
    build: Build,
    *,
    thumbnail: str | None = None,
    media: Sequence[str] = (),
    schematic: BuildSchematicSummary | None = None,
) -> sl.LayoutNode[ComponentsV2Target, sd.Request]:
    """Compose the full card from a build and its resolved resources."""
    name = build.catalogue_name
    heading = name.formal
    ranges = build.release_catalogue.ranges(
        build.versions if build.effective_version_names is None else build.effective_version_names
    )
    if declaration := build.compatibility:
        versions = compatibility_summary(declaration, ranges)
    else:
        versions = (
            ", ".join(map(str, ranges)) or build.version_spec or tr(t"build-card-unknown-version = Unknown").resolve()
        )
    showcase = [
        assignment.rendered
        for assignment in build.tags
        if assignment.definition.semantic_kind is TagSemanticKind.SHOWCASE
        and assignment.definition.moderation_status is TagModerationStatus.APPROVED
        and not assignment.definition.withdrawn
    ]
    tags = tr(t"build-card-tags = Tags")
    restrictions = _build_restrictions(build)
    description = build.description
    predecessor_id = build.predecessor_id
    iteration_note = user_inline_text(str(build.iteration_note))
    return sl.section(
        # A creator's name heads the card, so the whole catalogue name moves under it.
        sl.note(user_inline_text(name.inline))
        if name.distinct(build.display_name)
        else sl.note(user_inline_text(heading.second_line))
        if heading.second_line
        else None,
        restrictions and sl.paragraph(restrictions),
        description and user_markdown_paragraph(description),
        sl.paragraph(tr(t"build-card-predecessor = Based on #{predecessor_id!s} · {iteration_note}"))
        if build.predecessor_id
        else None,
        _field_section(tr(t"build-card-review-warnings = Review warnings"), *_review_warnings(build)),
        _attachment_review_action(build),
        _field_section(tr(t"build-card-size-performance = Size & performance"), *_performance(build)),
        _field_section(
            tr(t"build-card-compatibility = Compatibility"),
            sl.field(tr(t"build-card-field-versions = Versions"), versions),
        ),
        _field_section(tags, sl.field(tags, ", ".join(showcase))) if showcase else None,
        _field_section(tr(t"build-card-credits = Credits"), *_credits(build)),
        _field_section(tr(t"build-card-resources = Resources"), *_resources(build, schematic)),
        *(
            sl.media(*items, key=f"media-{index}")
            for index, items in enumerate(batched(media, V2Limits().gallery_items, strict=False))
        ),
        sl.note(
            tr(
                t"build-import-needs-verification = 🤖 A language model imported these build details. Verification is pending."
            )
        )
        if build.ai_generated
        else None,
        *_build_source(build),
        title=sl.heading(build_label(build, formal=True, render_name=user_inline_text)),
        accent=_status_tone(build.submission_status, build_id=build.id),
        thumbnail=thumbnail,
    )


def _field_section(title: Text, *fields: sl.semantic.Field) -> sl.LayoutNode[ComponentsV2Target, sd.Request] | None:
    return sl.section(sl.fields(*fields), title=sl.heading(title)) if fields else None


def _review_warnings(build: Build) -> Iterator[sl.semantic.Field]:
    if build.volume_conflict:
        calculated = build.calculated_volume
        submitted = build.reported_volume
        yield sl.field(
            tr(t"build-card-field-volume-discrepancy = ⚠ Volume discrepancy"),
            tr(
                t"build-volume-discrepancy = Dimensions imply {calculated} blocks. Submitted volume is {submitted} blocks."
            ),
        )
    if duplicates := build.extra_info.get("schematic_duplicates"):
        yield sl.field(tr(t"build-card-field-duplicate = ⚠ Possible duplicate"), _duplicate_summary(duplicates))
    if failures := build.extra_info.get("attachment_failures"):
        yield sl.field(
            tr(t"build-card-field-attachment-issues = ⚠ Attachment issues"), _attachment_failure_summary(failures)
        )


def _performance(build: Build) -> Iterator[sl.semantic.Field]:
    parameterized = isinstance(build, Door) and build.parameterization is not None
    if any(axis is not None for axis in build.dimensions) or (not parameterized and build.reported_volume is None):
        dimensions = f"{build.width or '?'} x {build.height or '?'} x {build.depth or '?'}"
        yield sl.field(
            tr(t"build-card-field-sample-dimensions = Sample dimensions")
            if parameterized
            else tr(t"build-card-field-dimensions = Build dimensions"),
            f"≈{dimensions}" if build.dimensions_approximate else dimensions,
        )
    volume, approximate = build.catalogue_volume
    if volume is not None:
        yield sl.field(
            tr(t"build-card-field-sample-volume = Sample volume")
            if parameterized
            else tr(t"build-card-field-volume = Volume"),
            f"{'≈' if approximate else ''}{volume}",
        )
    if isinstance(build, Door) and build.parameterization is not None:
        reported: list[str] = []
        volumes: list[str] = []
        for index, branch in enumerate(build.parameterization.branches, start=1):
            label = branch.label or (
                tr(t"build-card-configuration = Configuration {index}").resolve()
                if len(build.parameterization.branches) > 1
                else ""
            )
            context = " · ".join(part for part in (label, branch.domain) if part)
            prefix = f"{context}: " if context else ""
            axes = branch.reported_build_dimensions()
            if axes is not None:
                reported.append(
                    prefix
                    + " \N{MULTIPLICATION SIGN} ".join(
                        str(axis or "?") for axis in (axes.width, axes.height, axes.depth)
                    )
                )
            if branch.volume:
                volumes.append(prefix + branch.volume)
        if reported:
            yield sl.field(tr(t"build-card-field-reported-dimensions = Reported dimensions"), "\n".join(reported))
        if volumes:
            yield sl.field(tr(t"build-card-field-configuration-volumes = Configuration volumes"), "\n".join(volumes))

    timings = tuple(build.timings())
    unit = TimeUnit.for_timings(ticks for _, ticks, _ in timings)
    for name, ticks, approximate in timings:
        value = unit.text(ticks)
        yield sl.field(TIMING_LABELS[name], "≈" + value if approximate else value)


def _credits(build: Build) -> Iterator[sl.semantic.Field]:
    if build.credits:
        credits = ", ".join(
            credit.name if credit.role.value == "creator" else f"{credit.name} ({credit.role.value})"
            for credit in build.credits
        )
        creators = sorted(build.creators_ign)
        short = (f"{creators[0]} and {len(creators) - 1} others",) if len(creators) > 3 else ()
        yield sl.field(tr(t"build-card-field-creators = Creators"), credits, fallbacks=short)

    completion = build.completion_time
    if not completion and build.completion_at is not None:
        completion = build.completion_at.to_stdlib().date().isoformat()
    if completion:
        yield sl.field(tr(t"build-card-field-completion = Date Of Completion"), completion)
    if sponsor := build.sponsor:
        credit = (
            sponsor.display_name or sponsor.address or tr(t"build-card-paper-server = Public Paper server").resolve()
        )
        yield sl.field(
            tr(t"build-card-field-sponsor = Sponsoring Server"),
            truncate_display_text(credit, _SPONSOR_CREDIT_MAX_CHARACTERS),
        )


def _resources(build: Build, schematic: BuildSchematicSummary | None) -> Iterator[sl.semantic.Field]:
    schematic_label = tr(t"build-card-field-schematic = Schematic")
    if schematic is not None:
        caption, download = schematic_caption(
            schematic.width,
            schematic.height,
            schematic.length,
            filename=schematic.filename if schematic.multiple_files or len(build.schematic_urls) > 1 else None,
            download_url=schematic.download_url,
        )
        yield sl.field(schematic_label, caption, fallbacks=(download,))
        schematic_label = tr(t"build-card-field-submitted-schematics = Submitted schematic links")
    if build.sponsor and build.sponsor.website_url is not None:
        yield sl.field(
            tr(t"build-card-field-sponsor-site = Sponsor Website"),
            truncate_display_text(build.sponsor.website_url, _SPONSOR_WEBSITE_MAX_CHARACTERS),
        )
    if build.server_address:
        yield sl.field(tr(t"build-card-field-server = Server"), build.server_address)
        if build.server_coordinates:
            yield sl.field(tr(t"build-card-field-coordinates = Coordinates"), build.server_coordinates)
        if build.server_command:
            yield sl.field(tr(t"build-card-field-command = Command"), build.server_command)

    # Keep URLs whole when Discord needs a shorter field.
    for label, urls in (
        (tr(t"build-card-field-world-download = World Download"), build.world_download_urls),
        (schematic_label, build.schematic_urls),
        (tr(t"build-card-field-images = Images"), build.image_urls),
        (tr(t"build-card-field-videos = Videos"), build.video_urls),
    ):
        if urls:
            short = (f"{len(urls)} links — first: {urls[0]}", f"{len(urls)} links") if len(urls) > 1 else ()
            yield sl.field(label, ", ".join(urls), fallbacks=short)


def _attachment_review_action(build: Build) -> sl.LayoutNode[ComponentsV2Target, sd.Request] | None:
    if build.submission_status is BuildStatus.APPROVED and (
        build.extra_info.get("attachment_failures") or build.extra_info.get("attachment_resolutions")
    ):
        return sl.actions(
            sl.routed_action(
                tr(t"attachment-review-open = Review attachments"),
                review_attachments.custom_id(build_id=build.id),
                key="review",
            ),
            key="attachment-review",
            overflow="menu",
        )
    return None


def _build_source(build: Build) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request], ...]:
    # A draft preview renders an unsaved build, which has no ID yet.
    footer = (
        f"Submission ID: {build.id}"
        if build.id is not None  # pyright: ignore[reportUnnecessaryComparison]
        else "Preview · not submitted yet"
    )
    if build.edited_time is not None:
        footer += f" • Updated <t:{build.edited_time.timestamp()}:R>"
    note = sl.note(sl.plain(footer))
    for source in build.source_messages:
        if source.channel_id is not None and source.guild_id is not None and (jump_url := source.link):
            return (
                note,
                sl.actions(
                    sl.routed_action(
                        tr(t"build-source-open = Preview original"),
                        preview_build_source.custom_id(channel_id=source.channel_id, message_id=source.id),
                        key="preview",
                    ),
                    sl.link(tr(t"build-source-link = Original Discord message"), jump_url, key="jump"),
                    key="source-actions",
                    overflow="menu",
                ),
            )
    return (note,)


async def _get_media_urls(
    build: Build,
    media_previews: MediaPreviewClient,
    attached_images: Sequence[str] = (),
    attached_videos: Sequence[str] = (),
    mirrored_sources: set[str] | None = None,
) -> tuple[str | None, list[str]]:
    """Choose an image thumbnail and retain the remaining images and direct video files."""
    images = list(attached_images)
    video_previews: list[str] = []
    videos = list(attached_videos)
    for url in (*build.image_urls, *build.video_urls):
        if mirrored_sources and url in mirrored_sources:
            continue
        parsed = urlsplit(url)
        mimetype, _ = mimetypes.guess_type(parsed.path)
        if mimetype is not None and mimetype.startswith("image/"):
            images.append(url)
            continue
        if mimetype is not None and mimetype.startswith("video/"):
            videos.append(url)
            continue
        try:
            preview = await media_previews.get(url)
        except Exception:
            logger.warning("Could not resolve a build media preview", exc_info=True)
            continue
        image = preview["image"]
        if isinstance(image, str):
            (images if url in build.image_urls else video_previews).append(image)
        if video := preview["video"]:
            videos.append(video)

    # Page URLs are not valid image sources. Keep unresolved links in Resources.
    # Prefer submitted images or a video preview over a generated render for the thumbnail.
    images = list(dict.fromkeys((*(images or video_previews[:1]), *build.render_urls)))
    return (images[0] if images else None), list(dict.fromkeys((*images[1:], *videos)))


def _build_restrictions(build: Build) -> Text | None:
    """Describe locational and directional restrictions when present."""
    desc: list[sl.TextLike] = []

    restrictions = {name.casefold() for name in build.miscellaneous_restrictions}
    if "locational with fixes" in restrictions:
        desc.append(md_tr(t"build-card-locational-fixes = **Locational** with known fixes for each location."))
    if "directional with fixes" in restrictions:
        desc.append(md_tr(t"build-card-directional-fixes = **Directional** with known fixes for each direction."))

    return Text.join("\n", desc) if desc else None
