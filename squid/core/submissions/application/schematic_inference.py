"""Turn schematic evidence into suggestions for an explicitly reviewed draft."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.spec import FlyingMachineSpec
from squid.core.builds.form import match_choice
from squid.core.builds.form.fields import is_empty
from squid.core.errors import JSONValue
from squid.core.schematics.domain.components import ComponentEvidence, OldestRelease
from squid.core.schematics.domain.doors.detection import DoorDetection
from squid.core.schematics.domain.models import SchematicAnalysis, SchematicMetrics
from squid.core.submissions.application.drafts import StoredDraft
from squid.core.submissions.application.forms import SubmissionFormService
from squid.core.submissions.domain.schematics import DraftSchematicState
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.application.services import VersionService


@dataclass(frozen=True, slots=True)
class SchematicFieldSuggestion:
    field_id: str
    value: JSONValue
    evidence: str


@dataclass(frozen=True, slots=True)
class SchematicDetection:
    """A field-level conclusion drawn from schematic evidence."""

    field_id: str
    status: Literal["detected", "ambiguous", "not_detected"] = "not_detected"
    value: JSONValue = None
    reason: str = "No measurement is available for this field."


@dataclass(frozen=True, slots=True)
class SchematicSubmissionSuggestions:
    upload_id: UUID
    state: DraftSchematicState
    draft_revision: int
    suggestions: tuple[SchematicFieldSuggestion, ...] = ()
    detections: tuple[SchematicDetection, ...] = ()
    measurements: SchematicMetrics | None = None
    door: DoorDetection | None = None
    oldest_release: OldestRelease | None = None


class SchematicSubmissionInference:
    """Suggest form-valid facts without changing answers or asserting verified credits."""

    def __init__(self, forms: SubmissionFormService, versions: VersionService) -> None:
        self._forms = forms
        self._versions = versions

    def detect(self, analysis: SchematicAnalysis) -> tuple[tuple[SchematicDetection, ...], list[str]]:
        """Suggest a measurement only when every hallway interpretation agrees.

        Return detections and the pattern keys common to every placement.
        Measure the opening across the passage. Depth is the span of a matched
        closed arrangement, which may be much shorter than the captured tunnel.
        Missing patterns leave depth unknown. A vertical axis alone cannot
        distinguish a skydoor from a trapdoor. An opening without a frame is ambiguous
        and carries its size as the value, for the submitter to confirm.
        """
        fields = (
            "category",
            "patterns",
            "opening_width",
            "opening_height",
            "opening_depth",
            "door_orientation",
            "opening_time",
            "closing_time",
            "visible_opening_time",
            "visible_closing_time",
        )
        detections = {field: SchematicDetection(field) for field in fields}
        if analysis.door is None or not analysis.door.candidates:
            return tuple(detections.values()), []
        values: dict[str, set[int | str | None]] = {
            field: set() for field in ("opening_width", "opening_height", "opening_depth", "door_orientation")
        }
        patterns: set[tuple[str, ...]] = set()
        for hall in analysis.door.candidates:
            for width, height in hall.opening_sizes:
                values["opening_width"].add(width)
                values["opening_height"].add(height)
            values["door_orientation"].add("door" if hall.axis != 1 else None)
            if not hall.patterns:
                values["opening_depth"].add(None)
                patterns.add(())
            for match in hall.patterns:
                patterns.add(tuple(sorted(OFFICIAL_TAGS.without_implied(match.pattern_keys, "door"))))
                distances = [pos[hall.axis] for pos in match.blocks]
                values["opening_depth"].add(max(distances) - min(distances) + 1)
        agreed = sorted(set.intersection(*(set(keys) for keys in patterns)))
        if not all(hall.framed for hall in analysis.door.candidates):
            reason = "No frame was found, so this comes from the blocks that close the door."
            if any(patterns):
                shown: JSONValue = [list(keys) for keys in sorted(patterns)]
                detections["patterns"] = SchematicDetection("patterns", "ambiguous", shown, reason)
            for field, options in values.items():
                value = next(iter(options)) if len(options) == 1 else None
                detections[field] = SchematicDetection(field, "ambiguous", value, reason)
            return tuple(detections.values()), []
        if len(patterns) > 1:
            detections["patterns"] = SchematicDetection(
                "patterns",
                "ambiguous",
                [list(keys) for keys in sorted(patterns)],
                "Possible pattern combinations differ. Review the hallway matches.",
            )
        elif agreed:
            detections["patterns"] = SchematicDetection(
                "patterns", "detected", agreed, "Every matching placement has the same patterns."
            )
        for field, options in values.items():
            if len(options) == 1 and None not in options:
                detections[field] = SchematicDetection(
                    field, "detected", next(iter(options)), "All candidate hallway interpretations agree."
                )
            elif len(options) > 1:
                detections[field] = SchematicDetection(field, "ambiguous", reason="Hallway interpretations differ.")
        return tuple(detections.values()), agreed

    async def suggest(
        self,
        draft: StoredDraft,
        upload_id: UUID,
        state: DraftSchematicState,
        analysis: SchematicAnalysis | None,
        *,
        empty_only: bool = False,
    ) -> SchematicSubmissionSuggestions:
        if analysis is None or state is not DraftSchematicState.READY:
            return SchematicSubmissionSuggestions(upload_id, state, draft.snapshot.revision)
        manifest = await self._forms.manifest_revision(
            draft.snapshot.schema_id, draft.snapshot.schema_revision, locale=None
        )
        metrics = analysis.metrics
        candidates: list[SchematicFieldSuggestion] = []
        bounds = metrics.dimensions
        for field_id, value in (
            ("capture_width", bounds.width),
            ("capture_height", bounds.height),
            ("capture_depth", bounds.length),
        ):
            candidates.append(
                SchematicFieldSuggestion(
                    field_id,
                    value,
                    "Occupied schematic bounds (X/Y/Z). Confirm the selection and width/depth orientation; "
                    "these are not the door opening or rules-adjusted volume.",
                )
            )
        if draft.snapshot.category == "door" and any(
            is_empty(draft.snapshot.answers.get(suggestion.field_id)) for suggestion in candidates
        ):
            candidates.append(
                SchematicFieldSuggestion(
                    "dimensions_approximate",
                    value=True,
                    evidence="Static bounds cannot establish cumulative wiring extents over a full cycle.",
                )
            )
        if metrics.declared_name:
            candidates.append(
                SchematicFieldSuggestion("display_name", metrics.declared_name, "Embedded schematic name.")
            )
        if metrics.declared_author and 0 < len(metrics.declared_author.strip()) <= 255:
            credits: JSONValue = [credit.to_json() for credit in name_credits([metrics.declared_author])]
            candidates.append(
                SchematicFieldSuggestion("credits", credits, "Embedded author text; confirm attribution and role.")
            )
        if metrics.source_data_version is not None:
            label = await self._versions.label_for_data_version(metrics.source_data_version)
            if label:
                options = await self._forms.options("approved_source_versions", draft.snapshot.category, locale=None)
                key = match_choice(label, options.options)
                if key is not None:
                    candidates.append(
                        SchematicFieldSuggestion(
                            "source_version",
                            key,
                            "Declared schematic data version; this does not establish version compatibility.",
                        )
                    )
        if draft.snapshot.category == "flying_machine" and analysis.flight is not None and analysis.flight.modes:
            candidates.append(
                SchematicFieldSuggestion(
                    "movement_modes",
                    FlyingMachineSpec(modes=analysis.flight.modes).to_answer(),
                    "Measured by flying the schematic in FMDB's simulators.",
                )
            )
        detections, patterns = self.detect(analysis)
        if draft.snapshot.category == "flying_machine" and analysis.flight is not None and not analysis.flight.modes:
            detections = (*detections, SchematicDetection("movement_modes", reason=analysis.flight.reason))
        if draft.snapshot.category == "door":
            candidates.extend(
                SchematicFieldSuggestion(item.field_id, item.value, item.reason)
                for item in detections
                if item.status == "detected" and item.field_id != "patterns"
            )
            if patterns:
                options = await self._forms.options("approved_patterns", draft.snapshot.category, locale=None)
                if set(patterns) <= {choice.value for choice in options.options}:
                    candidates.append(
                        SchematicFieldSuggestion(
                            "patterns", patterns, "All candidate hallway interpretations share these patterns."
                        )
                    )
        if supported := ComponentEvidence.measure(
            metrics.block_counts, metrics.block_count, metrics.entity_count, draft.snapshot.category
        ).supported:
            options = await self._forms.options("approved_restrictions", draft.snapshot.category, locale=None)
            approved = {choice.value for choice in options.options}
            if keys := [key for key in supported if key in approved]:
                candidates.append(
                    SchematicFieldSuggestion(
                        "restrictions",
                        keys,
                        "Based on the uploaded block and entity inventory. Confirm the selection includes the whole build.",
                    )
                )
        suggestions: list[SchematicFieldSuggestion] = []
        if manifest is not None:
            for candidate in candidates:
                if empty_only and not is_empty(draft.snapshot.answers.get(candidate.field_id)):
                    continue
                answers = {**draft.snapshot.answers, candidate.field_id: candidate.value}
                errors = manifest.validate_answers(
                    draft.snapshot.category, answers, origin=draft.origin, require_complete=False
                )
                visible = manifest.visible_answers(draft.snapshot.category, answers, origin=draft.origin)
                if candidate.field_id not in errors and candidate.field_id in visible:
                    suggestions.append(candidate)
        return SchematicSubmissionSuggestions(
            upload_id,
            state,
            draft.snapshot.revision,
            tuple(suggestions),
            detections,
            metrics,
            analysis.door,
            OldestRelease.measure(metrics.block_counts),
        )
