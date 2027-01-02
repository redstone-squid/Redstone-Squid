"""Infer build submissions from messages, context, and attached images."""

import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from html import escape
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from squid.core.builds.application.inference_expansion import InferredDoorExpansion
from squid.core.builds.application.inference_source import SourceNotes, is_approximate, read_ticks, read_volume
from squid.core.builds.domain import BuildSpec, MediaLink, RestrictionField, RestrictionTypeLiteral, UnresolvedTags
from squid.core.builds.domain.credits import (
    Credit,
    CreditAttribution,
    CreditDetails,
    CreditKind,
    CreditRole,
    HandleText,
    read_creditee,
)
from squid.core.builds.domain.measurements import EntranceSpec
from squid.core.builds.domain.models import BuildKind, MediaTypeLiteral
from squid.core.builds.domain.spec import CategorySpec, DoorSpec, ExtenderSpec
from squid.core.builds.domain.timing import TIMING_FIELDS, TimingConvention
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.concurrency import run_all
from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.platforms import Platform
from squid.core.errors import ValidationError
from squid.core.messages.domain import MessageSnapshot
from squid.core.versions.domain import ReleaseCatalogue, VersionEntry

logger = logging.getLogger(__name__)


class InferredTiming(BaseModel):
    """One measured duration and any qualifications attached to that measurement."""

    model_config = ConfigDict(extra="forbid")

    value: str | None = Field(description="One duration with a unit, such as 1.35s or 27gt; no prose or arithmetic.")
    qualifier: str | None = Field(
        description=(
            "Source-stated input delays, reset/seamless timings, estimates, or caveats; "
            "never add these to the duration or repeat equivalent units."
        )
    )

    @property
    def ticks(self) -> int | None:
        return read_ticks(self.value)

    @property
    def approximate(self) -> bool:
        return is_approximate(self.value) or is_approximate(self.qualifier)


_UNSTATED = InferredTiming(value=None, qualifier=None)


class InferredLink(BaseModel):
    """A source URL and its media type when the text establishes one."""

    model_config = ConfigDict(extra="forbid")

    url: str
    media_type: Literal["image", "video", "world-download"] | None


class InferredAuthorNote(BaseModel):
    """An additional build fact quoted from one of its source messages."""

    model_config = ConfigDict(extra="forbid")

    source_message_id: int
    text: str = Field(description="A verbatim excerpt from that primary message; never a summary or a computed change.")


class InferredCredit(BaseModel):
    """A source-stated contribution, without guessing the identity's namespace."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        description="Source-stated name or alias next to the mention, rather than today's Discord display name."
    )
    kind: CreditKind = Field(
        description="`unknown` only when the source says the maker is unknown. `common` only when it says the "
        "design is common knowledge that no one in particular made. Never infer either from a missing credit."
    )
    role: CreditRole
    display_role: str | None = Field(default=None, description="Specific contribution in the author's own words.")
    source_message_id: int
    username: str | None = None
    subject: str | None = None
    channels: list[str] = Field(
        default_factory=list,
        description="YouTube channel or GitHub addresses the post gives as this person's own. Never a video.",
    )

    def details_in(self, content: str) -> CreditDetails | None:
        """The channels that `content` really gives, with the lines that give them as the source."""
        handles: list[HandleText] = []
        for address in dict.fromkeys(self.channels):
            try:
                found = address in content and Handle.parse(address).platform is not Platform.WEBSITE
            except ValidationError:
                continue
            if found:
                handles.append(HandleText(address))
        if not handles:
            return None
        quoted = [line.strip() for line in content.splitlines() if any(row.text in line for row in handles)]
        return CreditDetails(tuple(handles[:10]), "\n".join(quoted)[:1000])


class InferredBuild(BaseModel):
    """One build described by some of the primary messages in a bundle."""

    model_config = ConfigDict(extra="forbid")

    source_message_ids: list[int]
    timing_convention: TimingConvention | None = Field(
        default=None, description="Convention of the reported door timings, when established by the source."
    )
    build_category: Literal["Piston Door", "Entrance", "Piston Extender", "Flying Machine", "Utility"] | None = Field(
        description="Category of the whole primary build. A standalone feedtape is Utility; a piston door using one is Piston Door. "
        "Unrelated preceding doors do not establish this build's category. "
        "Terse posts can still describe builds. Null when the mechanism cannot be identified."
    )
    component_restrictions: list[str] = Field(
        description="Verbatim source component constraints. Contained alone does not claim contained slime blocks; "
        "non-sticky piston-less does not mean no sticky pistons."
    )
    wiring_placement_restrictions: list[str] = Field(
        description="Verbatim source wiring constraints. Never strengthen bare seamless or hipster "
        "to full seamless or full wall hipster."
    )
    animated_restrictions: list[str]
    miscellaneous_restrictions: list[str]
    door_type: list[str]
    door_orientation: Literal["Normal", "Skydoor", "Trapdoor"] | None
    door_width: int | None = Field(description="Opening width, including the horizontal opening plane of a trapdoor.")
    door_height: int | None = Field(
        description="Opening height (second opening dimension for a trapdoor), never the enclosing circuit height."
    )
    door_depth: int | None
    build_width: int | None = Field(description="Current enclosing width, excluding proposed target measurements.")
    build_height: int | None = Field(
        description="Current enclosing circuit height, including a trapdoor stated to be 3 high despite a 2x2 opening."
    )
    build_depth: int | None = Field(description="Current enclosing depth, excluding proposed target measurements.")
    dimensions_approximate: bool = Field(
        default=False, description="True when any reported enclosing dimension is explicitly approximate."
    )
    opening_time: InferredTiming | None = Field(
        description=(
            "Full/true opening movement duration; never a reset, input delay, or visible duration. "
            "For a reset-only measurement, leave value null and preserve its text in qualifier."
        )
    )
    closing_time: InferredTiming | None = Field(
        description=(
            "Full/true closing movement duration; never a reset, input delay, or visible duration. "
            "For a reset-only measurement, leave value null and preserve its text in qualifier."
        )
    )
    visible_opening_time: InferredTiming | None = Field(
        description="Explicitly stated visible opening duration, separately from full/true duration."
    )
    visible_closing_time: InferredTiming | None = Field(
        description="Explicitly stated visible closing duration, separately from full/true duration."
    )
    opening_reset_time: InferredTiming | None = Field(default=None, description="Explicit opening reset duration.")
    closing_reset_time: InferredTiming | None = Field(default=None, description="Explicit closing reset duration.")
    extender_orientation: Literal["Horizontal", "Upward", "Downward"] | None = None
    extension_length: int | None = Field(
        default=None,
        description=(
            "Extender stroke in blocks: double=2, triple=3, quad/quadruple=4. "
            "Folded circuit dimensions do not determine stroke length."
        ),
    )
    extension_time: InferredTiming | None = Field(default=None, description="Explicit extender extension duration.")
    retraction_time: InferredTiming | None = Field(default=None, description="Explicit extender retraction duration.")
    credits: list[InferredCredit] = Field(
        description="Every explicit attribution, including MC Username or IGN labels."
    )
    unresolved_versions: str | None = Field(
        description=(
            "Working Minecraft releases for the build as shown, before any proposed modifications. "
            "Exclude releases that would require changes to the build. Retain explicit incompatibilities with exclusions, "
            "e.g. 1.8+, !1.16+ when it breaks in 1.16+. Never infer compatibility from component availability."
        )
    )
    edition: Literal["Java", "Bedrock"] | None = Field(
        default=None, description="Explicit Minecraft edition, even when no release number is stated."
    )
    author_notes: list[InferredAuthorNote] = Field(
        description=(
            "Verbatim primary-message excerpts containing additional concrete facts, such as required mods/plugins, "
            "other operating requirements, proposed measurements or version modifications, "
            "limitations with their conditions, measurements and qualifications without a structured field, record-width ranges, "
            "explicit revision changes, or credits. Never write your own prose, compare posts, "
            "or calculate changes. Omit facts captured elsewhere and promotional text. Empty when none."
        )
    )
    confidence: Literal["high", "medium", "low"]
    display_name: str | None = Field(default=None, description="An explicit build title or name from the source.")
    door_expansion: InferredDoorExpansion | None = Field(
        default=None,
        description="Source-stated expandable door parameters, domains and formula branches. Preserve raw syntax, "
        "unknown bounds and evidence; never infer a minimum, constant timing or computed record region.",
    )
    volume: str | None = Field(
        default=None,
        description=(
            "Author-reported current bounding-box volume, preserving approximation and units such as ~96 blocks. "
            "Never calculate from dimensions or use a count of placed blocks. Quote formulas without a stated total "
            "in author_notes unless captured in door_expansion."
        ),
    )
    completion_time: str | None = Field(
        default=None,
        description=(
            "Completion date the author states, as YYYY, YYYY-MM or YYYY-MM-DD, never more precise than stated. "
            "Not a record date."
        ),
    )
    links: list[InferredLink] = Field(default_factory=list)
    review_notes: list[str] = Field(
        default_factory=list,
        description=(
            "Only concrete conflicts or ambiguities affecting build facts or attribution. "
            "No comments about wording, hype, missing optional facts, or whether a tag is approved. Empty when none."
        ),
    )

    @property
    def category(self) -> BuildKind | None:
        match self.build_category:
            case "Piston Door":
                return BuildKind.DOOR
            case "Entrance":
                return BuildKind.ENTRANCE
            case "Piston Extender":
                return BuildKind.EXTENDER
            case "Flying Machine":
                return BuildKind.FLYING_MACHINE
            case "Utility":
                return BuildKind.UTILITY
            case None:
                return None

    def details(self, sources: Mapping[int, str]) -> CategorySpec | None:
        """The measurements that belong to the build's category, ignoring any stated for another.

        `sources` holds the build's messages by ID, with whitespace collapsed, to check
        the door expansion against.
        """
        match self.category:
            case BuildKind.DOOR:
                orientation = self.door_orientation or "Normal"
                return self._with_opening(
                    DoorSpec(
                        orientation="Door" if orientation == "Normal" else orientation,
                        parameterization=self.door_expansion.to_domain(sources) if self.door_expansion else None,
                    )
                )
            case BuildKind.ENTRANCE:
                return self._with_opening(EntranceSpec())
            case BuildKind.EXTENDER:
                return ExtenderSpec(
                    orientation=self.extender_orientation,
                    extension_length=self.extension_length,
                    extension_time=(self.extension_time or _UNSTATED).ticks,
                    extension_time_approximate=(self.extension_time or _UNSTATED).approximate,
                    retraction_time=(self.retraction_time or _UNSTATED).ticks,
                    retraction_time_approximate=(self.retraction_time or _UNSTATED).approximate,
                )
            case _:
                return None

    def _with_opening[EntranceT: EntranceSpec](self, entrance: EntranceT) -> EntranceT:
        """Add the opening size and timings that doors and entrances share."""
        opening = self.opening_time or _UNSTATED
        closing = self.closing_time or _UNSTATED
        visible_opening = self.visible_opening_time or _UNSTATED
        visible_closing = self.visible_closing_time or _UNSTATED
        opening_reset = self.opening_reset_time or _UNSTATED
        closing_reset = self.closing_reset_time or _UNSTATED
        return replace(
            entrance,
            door_dimensions=(self.door_width, self.door_height, self.door_depth),
            normal_opening_time=opening.ticks,
            normal_opening_time_approximate=opening.approximate,
            normal_closing_time=closing.ticks,
            normal_closing_time_approximate=closing.approximate,
            visible_opening_time=visible_opening.ticks,
            visible_opening_time_approximate=visible_opening.approximate,
            visible_closing_time=visible_closing.ticks,
            visible_closing_time_approximate=visible_closing.approximate,
            opening_reset_time=opening_reset.ticks,
            opening_reset_time_approximate=opening_reset.approximate,
            closing_reset_time=closing_reset.ticks,
            closing_reset_time_approximate=closing_reset.approximate,
        )

    def links_in(self, contents: Sequence[str]) -> dict[str, MediaTypeLiteral | None]:
        """The web links that occur in one of `contents`, each with the first media type stated for it."""
        links: dict[str, MediaTypeLiteral | None] = {}
        for link in self.links:
            if MediaLink.is_web_url(link.url) and any(link.url in content for content in contents):
                links[link.url] = links.get(link.url) or link.media_type
        return links


class InferenceResult(BaseModel):
    """Structured result for a message bundle, which may contain no builds."""

    model_config = ConfigDict(extra="forbid")

    builds: list[InferredBuild]


@dataclass(frozen=True, slots=True)
class ContextIdentity:
    """Discord identity observed in a message's author or mention metadata."""

    user_id: int
    name: str
    username: str | None = None


@dataclass(frozen=True, slots=True)
class ContextMessage:
    """One normalized Discord message supplied to inference."""

    message_id: int
    author_name: str
    author_id: int
    content: str
    timestamp: str
    kind: Literal["primary", "reply_parent", "preceding"]
    attachment_summary: str = ""
    author_username: str | None = None
    mentions: tuple[ContextIdentity, ...] = ()


@dataclass(frozen=True, slots=True)
class InlineImage:
    """Image bytes supplied inline to a multimodal model."""

    data: bytes
    content_type: str
    source_message_id: int
    origin: Literal["attachment", "video_frame"]


@dataclass(frozen=True, slots=True)
class BuildInferenceInput:
    """Contextual message details required to infer builds, independent of Discord objects."""

    primary: tuple[ContextMessage, ...]
    context: tuple[ContextMessage, ...]
    images: tuple[InlineImage, ...]
    channel_id: int
    server_id: int | None

    @classmethod
    def from_single_message(
        cls,
        *,
        author_name: str,
        content: str,
        message_id: int,
        author_id: int,
        channel_id: int,
        server_id: int | None,
        timestamp: str = "",
        attachment_summary: str = "",
        images: Sequence[InlineImage] = (),
    ) -> BuildInferenceInput:
        """Create the common one-primary-message form used by simple callers."""
        message = ContextMessage(
            message_id=message_id,
            author_name=author_name,
            author_id=author_id,
            content=content,
            timestamp=timestamp,
            kind="primary",
            attachment_summary=attachment_summary,
        )
        return cls((message,), (), tuple(images), channel_id, server_id)


@dataclass(frozen=True, slots=True)
class InferredSpec:
    """A build spec inferred from Discord messages, with the messages it came from.

    `review_notes` is the model's commentary for reviewers, kept apart from the author's
    description.
    """

    spec: BuildSpec
    source_messages: tuple[MessageSnapshot, ...]
    review_notes: tuple[str, ...] = ()


class StructuredGenerator(Protocol):
    """Generate and validate a structured model response."""

    async def generate[T: BaseModel](
        self,
        system: str,
        user: str,
        schema: type[T],
        *,
        model: str,
        images: Sequence[InlineImage] = (),
        reasoning_effort: str | None = None,
    ) -> T | None: ...


class BuildTagVocabulary(Protocol):
    """Validate inferred names against recognized build metadata."""

    async def validate_restrictions(
        self, restrictions: list[str], type: RestrictionTypeLiteral, kind: BuildKind | None = None
    ) -> tuple[list[str], list[str]]: ...

    async def validate_door_types(self, door_types: list[str]) -> tuple[list[str], list[str]]: ...

    async def inference_vocabulary(self) -> str: ...


class ReleaseLister(Protocol):
    """List the catalogued releases."""

    async def list_all(self) -> Sequence[VersionEntry]: ...


class BuildInferenceService:
    """Turn structured model output into build drafts with recognized tag names."""

    def __init__(
        self, generator: StructuredGenerator, tags: BuildTagVocabulary, versions: ReleaseLister, system_prompt: str
    ) -> None:
        self._generator = generator
        self._tags = tags
        self._versions = versions
        self._system_prompt = system_prompt

    async def infer(
        self, source: BuildInferenceInput, *, model: str, reasoning_effort: str | None = None
    ) -> list[InferredSpec]:
        """Infer build specs from the primary messages and their supporting context.

        Discard inferred builds that reference no primary message. Keep recognized
        source messages in submission order, and preserve unknown tag names
        for review. A missing model result returns an empty list; provider and
        validation errors propagate to the caller.
        """
        vocabulary = await self._tags.inference_vocabulary()
        result = await self._generator.generate(
            f"{self._system_prompt}\n\nAPPROVED TAGS\n{vocabulary}",
            self._render_user_message(source),
            InferenceResult,
            model=model,
            images=source.images,
            reasoning_effort=reasoning_effort,
        )
        if result is None:
            return []

        primary_positions = {message.message_id: index for index, message in enumerate(source.primary)}
        source_uses = Counter(message_id for value in result.builds for message_id in set(value.source_message_ids))
        builds: list[InferredSpec] = []
        for inferred in result.builds:
            positions = sorted(
                {primary_positions[id_] for id_ in inferred.source_message_ids if id_ in primary_positions}
            )
            if not positions:
                logger.debug(
                    "Discarding inferred build with no valid primary source ids: %s", inferred.source_message_ids
                )
                continue
            resolved = [source.primary[index] for index in positions]
            # Keep each selected message separately so reviewers can trace the
            # inferred build to its text and follow-up attachments.
            source_messages = tuple(
                MessageSnapshot(
                    id=message.message_id,
                    guild_id=source.server_id,
                    channel_id=source.channel_id,
                    author_id=message.author_id,
                    content=message.content,
                    created_at=Instant.parse_iso(message.timestamp) if message.timestamp else None,
                )
                for message in resolved
            )
            spec = await self._apply_fields(
                await self._resolve_tags(inferred),
                inferred,
                source_messages,
                exclusive_source_ids=frozenset(
                    message.id for message in source_messages if source_uses[message.id] == 1
                ),
            )
            spec = replace(spec, credits=tuple(self._credits(inferred, resolved)))
            builds.append(InferredSpec(spec, source_messages, tuple(inferred.review_notes)))
        return builds

    @staticmethod
    def _credits(inferred: InferredBuild, messages: Sequence[ContextMessage]) -> list[Credit]:
        by_id = {message.message_id: message for message in messages}
        credits: list[Credit] = []
        for value in inferred.credits:
            message = by_id.get(value.source_message_id)
            if message is None:
                continue
            subject = value.subject
            name, username = value.name, value.username
            if value.kind in {CreditKind.NAME, CreditKind.UNKNOWN, CreditKind.COMMON}:
                # A model can mix a generic name with provider fields. Keep the
                # name without turning that inconsistency into an identity claim.
                subject = username = None
            elif value.kind is CreditKind.DISCORD:
                known = (
                    ContextIdentity(message.author_id, message.author_name, message.author_username),
                    *message.mentions,
                )
                mentioned_ids = set(re.findall(r"<@!?(\d+)>", message.content))
                if subject is None and name.strip() in mentioned_ids:
                    subject = name.strip()
                identity = next((person for person in known if str(person.user_id) == subject), None)
                if identity is None:
                    # Deleted or unavailable users can still have an explicit mention.
                    # Preserve its ID without inventing a current Discord username.
                    if subject in mentioned_ids:
                        username = None
                    else:
                        subject = None
                else:
                    # An old post may use an alias while Discord supplies today's
                    # display name. Both can refer to the same observed ID.
                    source_name = value.name.strip()
                    name = (
                        source_name
                        if source_name.casefold() not in {"", "me", "myself", "i", "author", "sender"}
                        and source_name in message.content
                        else identity.name
                    )
                    username = identity.username
            elif subject is not None and subject not in message.content:
                subject = None
            if username is not None:
                username = username.strip() or None
                if username is not None and len(username) > 255:
                    username = None
            try:
                display_role = (value.display_role or "").strip()
                if len(display_role) > 100 or len(display_role.splitlines()) > 1 or display_role not in message.content:
                    display_role = ""
                credit = Credit(
                    who=read_creditee(value.kind, name, username=username),
                    role=value.role,
                    display_role=display_role or None,
                    source_message_id=message.message_id,
                    details=None
                    if value.kind in {CreditKind.UNKNOWN, CreditKind.COMMON}
                    else value.details_in(message.content),
                )
            except ValidationError:
                logger.warning("Discarded invalid credit name for message %s", message.message_id)
                continue
            if subject is not None:
                try:
                    who = read_creditee(credit.kind, credit.name, username=username, subject=subject)
                    credit = replace(credit, who=who)
                except ValidationError:
                    logger.warning("Discarded invalid credit subject for message %s", message.message_id)
            if credit not in credits:
                credits.append(credit)
        if not any(credit.role in {CreditRole.CREATOR, CreditRole.DESIGNER} for credit in credits):
            sender = messages[0]
            credits.insert(
                0,
                Credit(
                    who=read_creditee(
                        CreditKind.DISCORD,
                        sender.author_name,
                        username=sender.author_username,
                        subject=str(sender.author_id),
                    ),
                    attribution=CreditAttribution.ASSUMED_SENDER,
                    source_message_id=sender.message_id,
                ),
            )
        return credits

    @staticmethod
    def _render_user_message(source: BuildInferenceInput) -> str:
        def render(message: ContextMessage) -> str:
            attributes = {
                "id": str(message.message_id),
                "author": message.author_name,
                "author_id": str(message.author_id),
                "author_username": message.author_username or "",
                "mentions": "; ".join(
                    f"{person.user_id}: {person.username or person.name} ({person.name})" for person in message.mentions
                ),
                "kind": message.kind,
                "timestamp": message.timestamp,
                "attachments": message.attachment_summary,
            }
            rendered_attributes = " ".join(f'{key}="{escape(value, quote=True)}"' for key, value in attributes.items())
            return f"  <message {rendered_attributes}>{escape(message.content)}</message>"

        primary = "\n".join(render(message) for message in source.primary)
        context = "\n".join(render(message) for message in source.context)
        return f"<messages>\n <primary>\n{primary}\n </primary>\n <context>\n{context}\n </context>\n</messages>"

    async def _resolve_tags(self, inferred: InferredBuild) -> BuildSpec:
        """Return the recognized restriction and pattern names, keeping the others as unresolved."""
        validations: dict[
            RestrictionField | Literal["patterns"], Callable[[], Awaitable[tuple[list[str], list[str]]]]
        ] = {}
        restriction_fields: tuple[tuple[list[str], RestrictionTypeLiteral, RestrictionField], ...] = (
            (inferred.component_restrictions, "component", "component_restrictions"),
            (inferred.wiring_placement_restrictions, "wiring-placement", "wiring_placement_restrictions"),
            (inferred.animated_restrictions, "animated", "animated_restrictions"),
            (inferred.miscellaneous_restrictions, "miscellaneous", "miscellaneous_restrictions"),
        )
        for values, restriction_type, destination in restriction_fields:
            if values:
                validations[destination] = partial(
                    self._tags.validate_restrictions, values, restriction_type, inferred.category
                )

        if inferred.door_type:
            validations["patterns"] = partial(self._tags.validate_door_types, inferred.door_type)

        results = await run_all(validations.values())
        # Keep unrecognized names: an automatic pipeline may submit this draft unreviewed.
        recognized_names: dict[RestrictionField | Literal["patterns"], tuple[str, ...]] = {}
        unresolved = UnresolvedTags()
        for destination, (recognized, unrecognized) in zip(validations, results, strict=True):
            recognized_names[destination] = tuple(recognized)
            if destination == "patterns":
                unresolved = unresolved.add(patterns=unrecognized)
            else:
                unresolved = unresolved.add(restrictions=((destination, name) for name in unrecognized))
        return BuildSpec(
            patterns=recognized_names.get("patterns", ()),
            wiring_placement_restrictions=recognized_names.get("wiring_placement_restrictions", ()),
            animated_restrictions=recognized_names.get("animated_restrictions", ()),
            component_restrictions=recognized_names.get("component_restrictions", ()),
            miscellaneous_restrictions=recognized_names.get("miscellaneous_restrictions", ()),
            unresolved=unresolved,
        )

    async def _apply_fields(
        self,
        spec: BuildSpec,
        inferred: InferredBuild,
        source_messages: tuple[MessageSnapshot, ...],
        *,
        exclusive_source_ids: frozenset[int],
    ) -> BuildSpec:
        """Add the inferred measurements, versions, links and description to `spec`.

        `exclusive_source_ids` names the messages that describe only this build.
        """
        contents = {message.id: message.content or "" for message in source_messages}
        sources = {id_: " ".join(content.split()) for id_, content in contents.items()}
        details = inferred.details(sources)

        # The description lists the model's notes, then facts it left out, then links of unknown type.
        notes = SourceNotes(sources)
        for note in inferred.author_notes:
            notes.quote(note.text, note.source_message_id)
        stated = (getattr(details, name, None) for name in TIMING_FIELDS)
        ticks = Counter(value for value in stated if value is not None)
        for id_, content in contents.items():
            # A message shared by several builds does not say which one these facts describe.
            if id_ in exclusive_source_ids:
                notes.recover_omissions(content, display_name=inferred.display_name, ticks=ticks)
        links = inferred.links_in(tuple(contents.values()))
        for url, media_type in links.items():
            if media_type is None:
                notes.mention(url)

        wording = (inferred.unresolved_versions or "").strip()
        releases = ReleaseCatalogue(entry.version for entry in await self._versions.list_all())
        compatibility, understood = VersionSpec.read(wording, inferred.edition or "Java", releases)
        if not understood:
            logger.warning("Could not read all of the inferred releases %r; retained for review", wording)

        return replace(
            spec,
            category=inferred.category,
            details=details,
            dimensions=(inferred.build_width, inferred.build_height, inferred.build_depth),
            dimensions_approximate=inferred.dimensions_approximate,
            reported_volume=read_volume(inferred.volume),
            reported_volume_approximate=is_approximate(inferred.volume),
            version_spec=compatibility,
            unresolved_versions=None if understood else wording,
            timing_convention=inferred.timing_convention if isinstance(details, EntranceSpec) else None,
            display_name=inferred.display_name,
            completion_time=(inferred.completion_time or "").strip() or None,
            links=tuple(MediaLink(url, media_type) for url, media_type in links.items() if media_type is not None),
            description="\n".join(notes.lines) or None,
        )
