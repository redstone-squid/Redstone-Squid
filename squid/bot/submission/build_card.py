"""Compose build cards for browsing, editing, and publication in Discord.

render_build_card resolves media and the schematic summary before composing, for
posts. Interactive screens place a BuildCard, which shows the text first. Callers
own destination selection and wrap the card with their controls or message payload.
"""

import logging
import mimetypes
from collections.abc import Callable, Iterator, Sequence
from dataclasses import KW_ONLY
from functools import partial
from itertools import batched
from typing import TYPE_CHECKING, Self, override
from urllib.parse import urlsplit

import squid_ui as ui
from squid.bot.catalogue.build_label import build_label
from squid.bot.catalogue.schematics.presentation import schematic_caption
from squid.bot.submission.attachment_display import attachment_issue_line
from squid.bot.submission.ui.attachment_review import review_attachments
from squid.bot.submission.ui.compatibility import summary as compatibility_summary
from squid.bot.submission.ui.expandable_size import expansion_summary, tile_summary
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
from squid.core.builds.domain.credits import CreditRole
from squid.core.builds.domain.door_form import ExpandableDoor, TileableDoor
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.models import AttachmentFailureInfo, SchematicDuplicateInfo
from squid.core.builds.models import Build, Door, FlyingMachine
from squid.core.i18n import tr
from squid.core.media.application.build_media import PublishedBuildMedia
from squid.core.observability import add_counter
from squid.core.tags.domain import TagModerationStatus, TagSemanticKind
from squid.core.vocabulary import CREDIT_ROLES, TIMING_LABELS
from squid_i18n import Text, md, md_tr, timestamp_text
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

logger = logging.getLogger(__name__)

type CardRenderer = Callable[[Build], ui.LayoutNode[ComponentsV2Target, Request]]
"""Draw a build's card for an interactive screen."""

PENDING = ui.Role("build.pending", base=ui.Tone.WARNING, marker="⏳ ")
APPROVED = ui.Role("build.approved", base=ui.Tone.SUCCESS)
REJECTED = ui.Role("build.rejected", base=ui.Tone.DANGER)

_NAME_MAX_CHARACTERS = 500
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


def _status_tone(status: BuildStatus | None, *, build_id: int | None) -> ui.Tone | ui.Role:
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
            return ui.Tone.NEUTRAL


async def render_build_card(
    build: Build,
    media_previews: MediaPreviewClient,
    *,
    schematic_summaries: BuildSchematicSummaryProvider | None = None,
    published_media: PublishedBuildMedia | None = None,
    web_url: str | None = None,
) -> ui.LayoutNode[ComponentsV2Target, Request]:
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
    thumbnail, media = await resolve_build_media(build, media_previews, published_media)
    return build_card(build, thumbnail=thumbnail, media=media, schematic=summary, web_url=web_url)


async def resolve_build_media(
    build: Build, media_previews: MediaPreviewClient, published_media: PublishedBuildMedia | None
) -> tuple[str | None, list[str]]:
    """Return a build's thumbnail and its remaining images and videos, preferring the retained copies."""
    mirrored_sources: set[str] = set()
    attached_images: list[str] = []
    attached_videos: list[str] = []
    if published_media is not None and build.submission_status is BuildStatus.APPROVED:
        items = [item for item in await published_media.gallery(build) if item.source_url != item.url]
        attached_images = [item.url for item in items if item.kind == "image"]
        attached_videos = [item.url for item in items if item.kind == "video"]
        mirrored_sources = {item.source_url for item in items if item.source_url}
    return await _get_media_urls(build, media_previews, attached_images, attached_videos, mirrored_sources)


class BuildCard(ui.Component[ComponentsV2Target, Request]):
    """A build card that appears at once and gains its media and schematic summary when they load.

    Until they load, or if loading them fails, it shows the card without them.
    """

    build: Build
    media_previews: MediaPreviewClient
    _: KW_ONLY
    schematic_summaries: BuildSchematicSummaryProvider | None = None
    published_media: PublishedBuildMedia | None = None
    web_url: str | None = None

    @override
    def setup(self) -> None:
        text_only = build_card(self.build, web_url=self.web_url)
        resolved = partial(
            render_build_card,
            self.build,
            self.media_previews,
            schematic_summaries=self.schematic_summaries,
            published_media=self.published_media,
            web_url=self.web_url,
        )
        self._card = ui.ErrorBoundary(ui.Suspense.load(resolved, text_only), lambda _: text_only)

    @classmethod
    def for_invocation(cls, client: RedstoneSquid, build: Build, *, web_link: bool = False) -> Self:
        """Draw the card with the media and schematic readers of the invocation drawing it.

        With `web_link`, an approved build links to its web page in place of the source preview.
        """
        application = client.current_application()
        site = client.notification_site_url
        return cls(
            build,
            client.media_previews,
            schematic_summaries=application.schematic_summaries,
            published_media=application.published_build_media,
            web_url=f"{site}/builds/{build.id}"
            if web_link and site and build.submission_status is BuildStatus.APPROVED
            else None,
        )

    @override
    def render(self) -> ui.ErrorBoundary[ComponentsV2Target, Request]:
        return self._card


def build_card(
    build: Build,
    *,
    thumbnail: str | None = None,
    media: Sequence[str] = (),
    schematic: BuildSchematicSummary | None = None,
    web_url: str | None = None,
) -> ui.LayoutNode[ComponentsV2Target, Request]:
    """Compose the full card from a build and its resolved resources.

    A `web_url` replaces the button that previews the source message.
    """
    name = build.catalogue_name
    heading = name.formal
    versions = ", ".join(map(str, build.version_ranges)) or compatibility_summary(build.version_spec)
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
    return ui.section(
        # A creator's name heads the card, so the whole catalogue name moves under it.
        ui.note(_card_name(name.reference))
        if name.distinct(build.display_name)
        else ui.note(_card_name(heading.second_line))
        if heading.second_line
        else None,
        restrictions and ui.paragraph(restrictions),
        description and user_markdown_paragraph(description),
        ui.paragraph(tr(t"build-card-predecessor = Based on #{predecessor_id!s} · {iteration_note}"))
        if build.predecessor_id
        else None,
        _field_section(tr(t"build-card-review-warnings = Review warnings"), *_review_warnings(build)),
        _attachment_review_action(build),
        _field_section(tr(t"build-card-size-performance = Size & performance"), *_performance(build)),
        _field_section(
            tr(t"build-card-compatibility = Compatibility"),
            ui.field(tr(t"build-card-field-versions = Versions"), versions),
        ),
        _field_section(tags, ui.field(tags, ", ".join(showcase))) if showcase else None,
        _field_section(tr(t"build-card-credits = Credits"), *_credits(build)),
        _field_section(tr(t"build-card-resources = Resources"), *_resources(build, schematic)),
        *(ui.media(*items) for items in batched(media, V2Limits().gallery_items, strict=False)),
        ui.note(
            tr(
                t"build-import-needs-verification = 🤖 A language model imported these build details. Verification is pending."
            )
        )
        if build.ai_generated
        else None,
        *_build_source(build, web_url),
        title=ui.heading(build_label(build, formal=True, render_name=_card_name)),
        accent=_status_tone(build.submission_status, build_id=build.id),
        thumbnail=thumbnail,
    )


def _card_name(name: str) -> Text:
    """A catalogue name, shortened when dozens of tags would leave no room for the rest of the card."""
    return user_inline_text(truncate_display_text(name, _NAME_MAX_CHARACTERS))


def _field_section(title: Text, *fields: ui.semantic.Field) -> ui.LayoutNode[ComponentsV2Target, Request] | None:
    return ui.section(ui.fields(*fields), title=ui.heading(title)) if fields else None


def _review_warnings(build: Build) -> Iterator[ui.semantic.Field]:
    size = build.pictured_size
    if size.volume_conflict:
        calculated = size.calculated_volume
        submitted = size.reported_volume
        yield ui.field(
            Text(t"{ui.Tone.WARNING.status_marker}{tr(t'build-card-field-volume-discrepancy = Volume discrepancy')}"),
            tr(
                t"build-volume-discrepancy = Dimensions imply {calculated} blocks. Submitted volume is {submitted} blocks."
            ),
        )
    if duplicates := build.extra_info.get("schematic_duplicates"):
        yield ui.field(
            Text(t"{ui.Tone.WARNING.status_marker}{tr(t'build-card-field-duplicate = Possible duplicate')}"),
            _duplicate_summary(duplicates),
        )
    if failures := build.extra_info.get("attachment_failures"):
        yield ui.field(
            Text(t"{ui.Tone.WARNING.status_marker}{tr(t'build-card-field-attachment-issues = Attachment issues')}"),
            _attachment_failure_summary(failures),
        )


def _variant_context(expansion: ExpansionFormulas, index: int) -> str:
    """Name the 1-based configuration and its condition before one of its values; empty for a lone plain one."""
    variant = expansion.branches[index - 1]
    label = variant.label or (
        tr(t"build-card-configuration = Configuration {index}").resolve() if len(expansion.branches) > 1 else ""
    )
    context = " · ".join(part for part in (label, variant.domain) if part)
    return f"{context}: " if context else ""


def _evidence_field(title: Text, lines: Sequence[str]) -> ui.semantic.Field:
    excerpt = [truncate_display_text(line, 100) for line in lines[:5]]
    if (count := len(lines) - 5) > 0:
        excerpt.append(tr(t"build-card-evidence-omitted = …and {count} more").resolve())
    return ui.field(title, "\n".join(lines), fallbacks=("\n".join(excerpt),))


def _performance(build: Build) -> Iterator[ui.semantic.Field]:
    """What the build measures. A door of more than one size says what it supports before its example."""
    scaling = build.scaling if isinstance(build, Door) else None
    match scaling:
        case TileableDoor(tile=tile) if tile is not None:
            yield ui.field(tr(t"build-card-field-tile = One tile"), tile_summary(tile))
        case ExpandableDoor(formulas=formulas):
            yield ui.field(tr(t"build-card-field-door-sizes = Door sizes"), expansion_summary(formulas))
            if formulas is not None:
                yield from _formulas(formulas)
        case _:
            pass
    sample = scaling is not None
    size = build.pictured_size
    if any(axis is not None for axis in size.dimensions) or (not sample and size.reported_volume is None):
        dimensions = " x ".join(str(axis or "?") for axis in size.dimensions)
        yield ui.field(
            tr(t"build-card-field-sample-dimensions = Sample dimensions")
            if sample
            else tr(t"build-card-field-dimensions = Build dimensions"),
            f"≈{dimensions}" if size.dimensions_approximate else dimensions,
        )
    volume, approximate = size.volume
    if volume is not None:
        yield ui.field(
            tr(t"build-card-field-sample-volume = Sample volume")
            if sample
            else tr(t"build-card-field-volume = Volume"),
            f"{'≈' if approximate else ''}{volume}",
        )

    if isinstance(build, FlyingMachine) and (modes := build.modes):
        lines = [
            f"{mode.speed:.3g} b/s ({x} {y} {z} every {mode.cycle_time}gt)"
            for mode in modes
            for x, y, z in (mode.displacement,)
        ]
        yield _evidence_field(tr(t"build-card-field-movements = Movement"), lines)
    timings = tuple(build.timings())
    unit = TimeUnit.for_timings(ticks for _, ticks, _ in timings)
    for name, ticks, approximate in timings:
        value = unit.text(ticks)
        yield ui.field(TIMING_LABELS[name], "≈" + value if approximate else value)


def _formulas(formulas: ExpansionFormulas) -> Iterator[ui.semantic.Field]:
    openings: list[str] = []
    dimensions: list[str] = []
    volumes: list[str] = []
    for index, variant in enumerate(formulas.branches, start=1):
        prefix = _variant_context(formulas, index)
        if (opening := variant.opening_formula()) is not None:
            openings.append(prefix + opening)
        if (axes := variant.reported_build_dimensions()) is not None:
            sides = (str(axis or "?") for axis in (axes.width, axes.height, axes.depth))
            dimensions.append(prefix + " \N{MULTIPLICATION SIGN} ".join(sides))
        if variant.volume:
            volumes.append(prefix + variant.volume)
    if raw := formulas.raw_description:
        openings.append(raw)
    for title, lines in (
        (tr(t"build-card-field-opening-formulas = Door size formula"), openings),
        (tr(t"build-card-field-reported-dimensions = Reported dimensions"), dimensions),
        (tr(t"build-card-field-configuration-volumes = Configuration volumes"), volumes),
    ):
        if lines:
            yield _evidence_field(title, lines)


def _credits(build: Build) -> Iterator[ui.semantic.Field]:
    if build.credits:
        credits = Text.join(
            ", ",
            (
                credit.name
                if credit.role is CreditRole.CREATOR
                else Text(t"{credit.name} ({CREDIT_ROLES[credit.role]})")
                for credit in build.credits
            ),
        )
        short: tuple[Text, ...] = ()
        if len(creators := sorted(build.creators_ign)) > 3:
            first, others = creators[0], len(creators) - 1
            short = (tr(t"build-card-creators-short = {first} and {others} others"),)
        yield ui.field(tr(t"build-card-field-creators = Creators"), credits, fallbacks=short)

    completion = build.completion_time
    if not completion and build.completion_at is not None:
        completion = build.completion_at.to_stdlib().date().isoformat()
    if completion:
        yield ui.field(tr(t"build-card-field-completion = Date Of Completion"), completion)
    if sponsor := build.sponsor:
        credit = (
            sponsor.display_name or sponsor.address or tr(t"build-card-paper-server = Public Paper server").resolve()
        )
        yield ui.field(
            tr(t"build-card-field-sponsor = Sponsoring Server"),
            truncate_display_text(credit, _SPONSOR_CREDIT_MAX_CHARACTERS),
        )


def _resources(build: Build, schematic: BuildSchematicSummary | None) -> Iterator[ui.semantic.Field]:
    schematic_label = tr(t"build-card-field-schematic = Schematic")
    if schematic is not None:
        caption, download = schematic_caption(
            schematic.width,
            schematic.height,
            schematic.length,
            filename=schematic.filename if schematic.multiple_files or len(build.schematic_urls) > 1 else None,
            download_url=schematic.download_url,
        )
        if schematic.license is None:
            terms = tr(t"build-card-schematic-view-only = View only")
            yield ui.field(schematic_label, Text(t"{caption} · {terms}"), fallbacks=(terms,))
        else:
            terms = schematic.license.label
            yield ui.field(
                schematic_label, Text(t"{caption} · {terms}"), fallbacks=(Text(t"{download} · {terms}"), download)
            )
        schematic_label = tr(t"build-card-field-submitted-schematics = Submitted schematic links")
    if build.sponsor and build.sponsor.website_url is not None:
        yield ui.field(
            tr(t"build-card-field-sponsor-site = Sponsor Website"),
            truncate_display_text(build.sponsor.website_url, _SPONSOR_WEBSITE_MAX_CHARACTERS),
        )
    if build.server_address:
        yield ui.field(tr(t"build-card-field-server = Server"), build.server_address)
        if build.server_coordinates:
            yield ui.field(tr(t"build-card-field-coordinates = Coordinates"), build.server_coordinates)
        if build.server_command:
            yield ui.field(
                tr(t"build-card-field-command = Command"),
                build.server_command,
                fallbacks=(truncate_display_text(build.server_command, 200),),
            )

    for entry in build.catalogue_entries:
        yield ui.field(entry.label, md(t"[{entry.reference}]({entry.url})"))

    # Keep URLs whole when Discord needs a shorter field.
    for label, urls in (
        (tr(t"build-card-field-world-download = World Download"), build.world_download_urls),
        (schematic_label, build.schematic_urls),
        (tr(t"build-card-field-images = Images"), build.image_urls),
        (tr(t"build-card-field-videos = Videos"), build.video_urls),
    ):
        if urls:
            links: tuple[Text, ...] = ()
            if (count := len(urls)) > 1:
                first = urls[0]
                links = (
                    tr(t"build-card-links-first = {count} links — first: {first}"),
                    tr(t"build-card-links = {count} links"),
                )
            yield ui.field(label, ", ".join(urls), fallbacks=links)


def _attachment_review_action(build: Build) -> ui.LayoutNode[ComponentsV2Target, Request] | None:
    if build.submission_status is BuildStatus.APPROVED and build.extra_info.get("attachment_failures"):
        return ui.actions(
            ui.action(
                tr(t"attachment-review-open = Review attachments"),
                review_attachments.bind(build_id=build.id),
            ),
            overflow="menu",
        )
    return None


def _build_source(
    build: Build, web_url: str | None
) -> tuple[ui.Conditional[ui.LayoutNode[ComponentsV2Target, Request]], ...]:
    # A draft preview renders an unsaved build, which has no ID yet.
    build_id = build.id
    footer = (
        tr(t"build-card-id = Submission ID: {build_id!s}")
        if build_id is not None  # pyright: ignore[reportUnnecessaryComparison]
        else tr(t"build-card-preview = Preview · not submitted yet")
    )
    if build.edited_time is not None:
        updated = timestamp_text(build.edited_time.to_stdlib(), style="R")
        footer = Text(t"{footer} • {tr(t'build-card-updated = Updated {updated}')}")
    source, jump_url = next(
        (
            (message, link)
            for message in build.source_messages
            if message.channel_id is not None and (link := message.link)
        ),
        (None, None),
    )
    actions = (
        web_url and ui.link(tr(t"build-card-view-web = Open on web"), web_url),
        not web_url
        and source is not None
        and source.channel_id is not None
        and ui.action(
            tr(t"build-source-open = Preview original"),
            preview_build_source.bind(channel_id=source.channel_id, message_id=source.id),
        ),
        jump_url and ui.link(tr(t"build-source-link = Original Discord message"), jump_url),
    )
    return (ui.note(footer), any(actions) and ui.actions(*actions, overflow="menu"))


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
    desc: list[ui.TextLike] = []

    restrictions = {name.casefold() for name in build.miscellaneous_restrictions}
    if "locational with fixes" in restrictions:
        desc.append(md_tr(t"build-card-locational-fixes = **Locational** with known fixes for each location."))
    if "directional with fixes" in restrictions:
        desc.append(md_tr(t"build-card-directional-fixes = **Directional** with known fixes for each direction."))

    return Text.join("\n", desc) if desc else None
