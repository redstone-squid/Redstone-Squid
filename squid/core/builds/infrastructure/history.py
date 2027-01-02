"""Capture persisted build aggregates in the same transaction as their changes."""

from collections.abc import Callable, Collection, Mapping, Sequence
from copy import deepcopy
from typing import cast

from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.catalogues import ExternalCatalogue
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.builds.history import (
    BuildEditContext,
    BuildHistoryDetail,
    BuildHistorySummary,
    BuildLastEdit,
    BuildPublication,
    BuildStateSnapshot,
    HistoryActor,
    HistoryChange,
    HistoryOperation,
    PublicBuildRevision,
)
from squid.core.builds.history_models import BuildHistoryEntry, BuildHistorySnapshot
from squid.core.builds.models import Build
from squid.core.creators.infrastructure.names import history_actors
from squid.core.pagination import FIRST_PAGE, MAX_PAGE_OFFSET, Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.models import TagDefinition
from squid.core.voting.domain import VoteStatus
from squid.core.voting.models import BuildVoteSession, VoteSession


class BuildHistoryQueries:
    """Trusted transaction-bound queries; snapshots are loaded only for entry detail."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def publication(self, build: Build) -> BuildPublication:
        session = self._active_session()
        old = aliased(BuildHistorySnapshot)
        published = (
            BuildHistorySnapshot.snapshot["build"]["submission_status"].as_integer() == BuildStatus.APPROVED.value
        )
        previously = old.snapshot["build"]["submission_status"].as_integer()
        # A migrated baseline observes an already approved build but cannot date its approval.
        approval = (
            func.max(BuildHistoryEntry.recorded_at)
            .filter(previously.is_distinct_from(BuildStatus.APPROVED.value), BuildHistoryEntry.operation != "baseline")
            .over()
        )
        row = (
            await session.execute(
                select(
                    BuildHistoryEntry.recorded_at,
                    BuildHistoryEntry.operation,
                    approval,
                    func.count().over(),
                    BuildHistoryEntry.actor_account_id,
                )
                .join(BuildHistorySnapshot, BuildHistorySnapshot.id == BuildHistoryEntry.after_state_id)
                .outerjoin(old, old.id == BuildHistoryEntry.before_state_id)
                .where(BuildHistoryEntry.build_id == build.id, published)
                .order_by(BuildHistoryEntry.id.desc())
                .limit(1)
            )
        ).one_or_none()
        vote = None
        if build.submission_status is BuildStatus.PENDING:
            vote = await session.scalar(
                select(BuildVoteSession.vote_session_id)
                .join(VoteSession, VoteSession.id == BuildVoteSession.vote_session_id)
                .where(BuildVoteSession.build_id == build.id, VoteSession.status == VoteStatus.OPEN)
                .order_by(BuildVoteSession.vote_session_id.desc())
                .limit(1)
            )
        submitter_id = build.submitter_account_id
        editor_id = None if row is None else row.actor_account_id
        actors = await history_actors(session, {i for i in (submitter_id, editor_id) if i is not None})
        submitter = None if submitter_id is None else actors.get(submitter_id)
        if row is None:
            return BuildPublication(submitted_by=submitter, vote_session_id=vote)
        at, operation, approved, count, _ = row
        edit = (
            None
            if operation in {"baseline", "create"}
            else BuildLastEdit(at.to_stdlib(), None if editor_id is None else actors.get(editor_id))
        )
        return BuildPublication(approved.to_stdlib() if approved else None, submitter, edit, count, vote)

    async def submitters(self, build_ids: Sequence[int]) -> dict[int, HistoryActor]:
        """Who submitted each build, named for moderators: hidden profiles keep their names."""
        session = self._active_session()
        rows = await session.execute(select(Build.id, Build.submitter_account_id).where(Build.id.in_(build_ids)))
        submitters = {build_id: account_id for build_id, account_id in rows if account_id is not None}
        actors = await history_actors(session, set(submitters.values()), private=True)
        return {build_id: actors[account_id] for build_id, account_id in submitters.items() if account_id in actors}

    async def public_page(
        self, build_id: int, labels: Mapping[str, str], *, selector: PageSelector, page_size: int
    ) -> Page[PublicBuildRevision]:
        before = aliased(BuildHistorySnapshot)
        after = aliased(BuildHistorySnapshot)
        statement = (
            select(BuildHistoryEntry, before, after)
            .select_from(BuildHistoryEntry)
            .join(after, after.id == BuildHistoryEntry.after_state_id)
            .outerjoin(before, before.id == BuildHistoryEntry.before_state_id)
            .where(
                BuildHistoryEntry.build_id == build_id,
                after.snapshot["build"]["submission_status"].as_integer() == BuildStatus.APPROVED.value,
            )
        )
        session = self._active_session()
        page = await KeysetOrder("newest", BuildHistoryEntry.id, BuildHistoryEntry.id, descending=True).page(
            session, statement, selector, page_size=page_size
        )
        actors = await history_actors(
            session, {entry.actor_account_id for entry, _, _ in page.items if entry.actor_account_id is not None}
        )
        items: list[PublicBuildRevision] = []
        for entry, old, new in page.items:
            previous = self.public_fields(old)
            current = self.public_fields(new)
            changes = tuple(
                HistoryChange(key, labels.get(key, key), previous.get(key), current.get(key))
                for key in sorted(previous.keys() | current.keys())
                if previous.get(key) != current.get(key)
            )
            items.append(
                PublicBuildRevision(
                    new.build_revision,
                    entry.recorded_at.to_stdlib(),
                    None if entry.actor_account_id is None else actors.get(entry.actor_account_id),
                    cast(HistoryOperation, entry.operation),
                    changes,
                    entry.comment,
                )
            )
        return page.with_items(items)

    @staticmethod
    def public_fields(state: BuildHistorySnapshot | None) -> dict[str, JsonValue]:
        """Project public edit fields, omitting the private side of an approval transition."""
        if state is None:
            return {}
        build = state.snapshot.get("build")
        if not isinstance(build, dict) or build.get("submission_status") != BuildStatus.APPROVED.value:
            return {}
        return BuildHistoryQueries._edit_fields(state, build)

    @staticmethod
    def _edit_fields(state: BuildHistorySnapshot, build: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """The recorded facts that both the public history and a review show, by edit-form field."""
        fields: dict[str, JsonValue] = {}
        for section, names in (
            (
                "build",
                {
                    "display_name": "display_name",
                    "description": "description",
                    "width": "capture_width",
                    "height": "capture_height",
                    "depth": "capture_depth",
                    "dimensions_approximate": "dimensions_approximate",
                    "reported_volume": "reported_volume",
                    "reported_volume_approximate": "reported_volume_approximate",
                    "version_spec": "version_spec",
                    "timing_convention": "timing_convention",
                    "category": "category",
                    "predecessor_id": "earlier_version",
                    "iteration_note": "iteration_note",
                },
            ),
            (
                "doors" if build.get("category") == "Door" else "entrances",
                {
                    "door_width": "opening_width",
                    "door_height": "opening_height",
                    "door_depth": "opening_depth",
                    "normal_opening_time": "opening_time",
                    "normal_closing_time": "closing_time",
                    "visible_opening_time": "visible_opening_time",
                    "visible_closing_time": "visible_closing_time",
                    "opening_reset_time": "opening_reset_time",
                    "closing_reset_time": "closing_reset_time",
                    "normal_opening_time_approximate": "opening_time_approximate",
                    "normal_closing_time_approximate": "closing_time_approximate",
                    "visible_opening_time_approximate": "visible_opening_time_approximate",
                    "visible_closing_time_approximate": "visible_closing_time_approximate",
                    "opening_reset_time_approximate": "opening_reset_time_approximate",
                    "closing_reset_time_approximate": "closing_reset_time_approximate",
                },
            ),
            ("doors", {"orientation": "door_orientation"}),
            (
                "extenders",
                {
                    "orientation": "movement_orientation",
                    "extension_length": "extension_length",
                    "extension_time": "extension_time",
                    "retraction_time": "retraction_time",
                    "extension_reset_time": "extension_reset_time",
                    "retraction_reset_time": "retraction_reset_time",
                    "extension_time_approximate": "extension_time_approximate",
                    "retraction_time_approximate": "retraction_time_approximate",
                    "extension_reset_time_approximate": "extension_reset_time_approximate",
                    "retraction_reset_time_approximate": "retraction_reset_time_approximate",
                },
            ),
        ):
            values = state.snapshot.get(section)
            if isinstance(values, dict):
                fields.update(
                    {
                        field: values.get(column, False) if field.endswith("_approximate") else values.get(column)
                        for column, field in names.items()
                    }
                )
        if "release_declaration" in build:
            fields["version_spec"] = VersionSpec.from_legacy(build["release_declaration"]).model_dump(mode="json")
        if isinstance(machine := state.snapshot.get("flying_machines"), dict):
            fields["movement_modes"] = machine["modes"]
        credits = state.snapshot.get("credits", state.snapshot.get("creators"))
        if isinstance(credits, list):
            fields["credits"] = [credit.get("name") for credit in credits if isinstance(credit, dict)]
        return fields

    async def reviewed_states(
        self, build_id: int, revisions: Collection[int]
    ) -> dict[int, tuple[dict[str, JsonValue], dict[str, JsonValue]]]:
        """A build's facts before and after the edits that produced `revisions`, for its review.

        Sizes are one fact each, and tags are named. Revisions without recorded history are left out.
        """
        if not revisions:
            return {}
        session = self._active_session()
        before = aliased(BuildHistorySnapshot)
        after = aliased(BuildHistorySnapshot)
        rows = (
            await session.execute(
                select(before, after)
                .select_from(BuildHistoryEntry)
                .join(before, before.id == BuildHistoryEntry.before_state_id)
                .join(after, after.id == BuildHistoryEntry.after_state_id)
                .where(BuildHistoryEntry.build_id == build_id, after.build_revision.in_(revisions))
                .order_by(BuildHistoryEntry.id)
            )
        ).all()
        tag_ids = {
            tag["tag_id"]
            for row in rows
            for state in row
            for tag in cast(list[dict[str, int]], state.snapshot.get("tags", []))
        }
        tags = {
            tag.id: tag for tag in await session.scalars(select(TagDefinition).where(TagDefinition.id.in_(tag_ids)))
        }
        return {
            new.build_revision: (self._review_fields(old, tags), self._review_fields(new, tags)) for old, new in rows
        }

    @classmethod
    def _review_fields(cls, state: BuildHistorySnapshot, tags: Mapping[int, TagDefinition]) -> dict[str, JsonValue]:
        snapshot = state.snapshot
        build = cast(dict[str, JsonValue], snapshot["build"])
        fields = cls._edit_fields(state, build)
        for name, prefix in (("dimensions", "capture"), ("door_dimensions", "opening")):
            sides = {side: fields.pop(f"{prefix}_{side}", None) for side in ("width", "height", "depth")}
            fields[name] = cast(JsonValue, sides) if any(side is not None for side in sides.values()) else None
        extra = build.get("extra_info")
        unmatched = extra if isinstance(extra, dict) else {}
        unknown_restrictions = unmatched.get("unknown_restrictions")
        names: dict[str, list[JsonValue]] = {
            "patterns": list(cast(list[JsonValue], unmatched.get("unknown_patterns") or [])),
            "restrictions": [
                name
                for group in (unknown_restrictions.values() if isinstance(unknown_restrictions, dict) else ())
                for name in cast(list[JsonValue], group)
            ],
            "community_tags": list(cast(list[JsonValue], unmatched.get("unknown_showcase_tags") or [])),
        }
        groups = {
            TagSemanticKind.PATTERN: "patterns",
            TagSemanticKind.RESTRICTION: "restrictions",
            TagSemanticKind.SHOWCASE: "community_tags",
        }
        for assigned in cast(list[dict[str, JsonValue]], snapshot.get("tags", [])):
            tag = tags.get(cast(int, assigned["tag_id"]))
            if tag is None:
                continue
            values = (assigned.get(f"{kind}_value") for kind in ("numeric", "text", "boolean"))
            value = next((value for value in values if value is not None), None)
            names[groups[tag.semantic_kind]].append(
                tag.display_name if value is None else f"{tag.display_name}: {value}"
            )
        fields |= {name: cast(JsonValue, sorted(map(str, values))) for name, values in names.items()}
        doors = snapshot.get("doors")
        details: dict[str, JsonValue] = {
            "door_expansion": doors.get("expansion") if isinstance(doors, dict) else None,
            "completion_date": build.get("completion_time"),
            "completion_evidence": build.get("completion_evidence"),
            "record_eligible": build.get("record_eligible"),
            "server_ip": build.get("server_address"),
            "coordinates": build.get("server_coordinates"),
            "command_to_get_to_build": build.get("server_command"),
            "links": [link["url"] for link in cast(list[dict[str, JsonValue]], snapshot.get("links", []))],
            "catalogue_entries": [
                ExternalCatalogue(cast(str, entry["catalogue"])).reference(cast(str, entry["entry_id"]))
                for entry in cast(list[dict[str, JsonValue]], snapshot.get("catalogue_entries", []))
            ],
            "schematics": [
                file["original_filename"] for file in cast(list[dict[str, JsonValue]], snapshot.get("schematics", []))
            ],
            "media": build.get("retained_media_ids"),
        }
        return fields | details

    async def list_history(
        self, build_id: int, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20
    ) -> Page[BuildHistorySummary]:
        if not 1 <= page_size <= 100:
            msg = "page_size must be between 1 and 100"
            raise ValueError(msg)
        if selector.offset is not None and not 0 <= selector.offset <= MAX_PAGE_OFFSET:
            msg = "offset must be between 0 and MAX_PAGE_OFFSET"
            raise ValueError(msg)
        before = aliased(BuildHistorySnapshot)
        after = aliased(BuildHistorySnapshot)
        statement = (
            select(BuildHistoryEntry, before.build_revision, after.build_revision)
            .outerjoin(before, before.id == BuildHistoryEntry.before_state_id)
            .outerjoin(after, after.id == BuildHistoryEntry.after_state_id)
            .where(BuildHistoryEntry.build_id == build_id)
        )
        session = self._active_session()
        order = KeysetOrder("newest", BuildHistoryEntry.id, BuildHistoryEntry.id, descending=True)
        page = await order.page(session, statement, selector, page_size=page_size)
        return page.with_items(_summary(record, old, new) for record, old, new in page.items)

    async def get_history_entry(self, build_id: int, entry_id: int) -> BuildHistoryDetail | None:
        session = self._active_session()
        record = await session.scalar(
            select(BuildHistoryEntry).where(BuildHistoryEntry.id == entry_id, BuildHistoryEntry.build_id == build_id)
        )
        if record is None:
            return None
        before = await session.get(BuildHistorySnapshot, record.before_state_id) if record.before_state_id else None
        after = await session.get(BuildHistorySnapshot, record.after_state_id) if record.after_state_id else None
        summary = _summary(record, before.build_revision if before else None, after.build_revision if after else None)
        return BuildHistoryDetail(
            id=summary.id,
            build_id=summary.build_id,
            recorded_at=summary.recorded_at,
            context=summary.context,
            before_revision=summary.before_revision,
            after_revision=summary.after_revision,
            before=_decode(before),
            after=_decode(after),
        )


def _decode(state: BuildHistorySnapshot | None) -> BuildStateSnapshot | None:
    return (
        None
        if state is None
        else BuildStateSnapshot(
            schema_version=state.schema_version, revision=state.build_revision, payload=deepcopy(state.snapshot)
        )
    )


def _summary(record: BuildHistoryEntry, before: int | None, after: int | None) -> BuildHistorySummary:
    return BuildHistorySummary(
        id=record.id,
        build_id=record.build_id,
        recorded_at=record.recorded_at,
        before_revision=before,
        after_revision=after,
        context=BuildEditContext(
            operation=cast(HistoryOperation, record.operation),
            source=record.source,
            comment=record.comment,
            actor_account_id=record.actor_account_id,
            actor_system=record.actor_system,
            correlation_kind=record.correlation_kind,
            correlation_id=record.correlation_id,
            operation_id=record.operation_id,
        ),
    )
