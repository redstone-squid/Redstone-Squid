"""Convert model expansion claims into partial, source-grounded storage facts."""

import logging
import re
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from squid.core.builds.domain.expansion import (
    ExpansionBuildDimensions,
    ExpansionEvidence,
    ExpansionFormulas,
    ExpansionParameter,
    ExpansionVariant,
    ExpansionVariantFacts,
    PositiveInteger,
    SourceText,
)

logger = logging.getLogger(__name__)


class InferredExpansionParameter(BaseModel):
    """Allow incomplete model bounds until the application reconciles them."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    name: str = Field(min_length=1, max_length=64)
    meaning: SourceText | None = None
    minimum: int | None = Field(
        default=None, ge=0, strict=True, description="Source-stated lower bound, including explicit ranges."
    )
    maximum_kind: Literal["unknown", "finite", "unbounded"] = Field(
        default="unknown", description="Use finite with a numeric maximum; unbounded only when explicitly stated."
    )
    maximum: int | None = Field(
        default=None, ge=0, strict=True, description="Source-stated upper bound; required with finite."
    )
    initial_steps: list[PositiveInteger] | None = Field(default=None, max_length=64)
    repeating_steps: list[PositiveInteger] | None = Field(default=None, min_length=1, max_length=64)


class InferredDoorExpansion(BaseModel):
    """The model's wire shape, before conditional validation and source checks."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    schema_version: Literal[1] = 1
    raw_description: SourceText | None = Field(
        default=None, description="Verbatim primary-source excerpts; leave null instead of writing a summary."
    )
    parameters: list[InferredExpansionParameter] = Field(default_factory=list, max_length=16)
    branches: list[ExpansionVariantFacts] = Field(default_factory=list, max_length=64)
    evidence: list[ExpansionEvidence] = Field(default_factory=list, max_length=64)

    def to_domain(self, sources: Mapping[int, str]) -> ExpansionFormulas | None:
        """Keep partial facts without guessing bounds or trusting invented quotations.

        Sources contain only this candidate's selected primary messages, with
        whitespace normalized. Parameter names, opening, domain, volume and timing
        expressions, completion times, evidence and the raw description are kept
        only when they occur there; unsupported algebra remains unevaluated source
        text. Labels, parameter meanings, bounds, steps and timing units are the
        model's reading of the source and are not checked against it.

        Returns:
            The grounded document, or None when no fact survives. A stored document
            marks the door as a family, so an empty one must not be saved.
        """
        parameters: dict[str, ExpansionParameter] = {}
        for value in self.parameters:
            if value.name in parameters or _quote(value.name, sources) is None:
                continue
            fields = value.model_dump()
            if value.maximum is None and value.maximum_kind == "finite":
                fields["maximum_kind"] = "unknown"
            elif value.maximum is not None:
                fields["maximum_kind"] = "finite"
            if value.minimum is not None and value.maximum is not None and value.minimum > value.maximum:
                fields.update(minimum=None, maximum=None, maximum_kind="unknown")
            try:
                parameters[value.name] = ExpansionParameter.model_validate(fields)
            except ValidationError:
                logger.warning("Discarded invalid inferred expansion parameter")

        evidence = _ground_evidence(self.evidence, sources)
        variants: list[ExpansionVariant] = []
        for variant in self.branches:
            updates: dict[str, object] = {}
            branch_evidence = _ground_evidence(variant.evidence, sources)
            if variant.build_dimensions is not None:
                axes = {
                    axis: value
                    for axis, value in variant.build_dimensions
                    if value is not None and _quote(str(value), sources) is not None
                }
                updates["build_dimensions"] = ExpansionBuildDimensions.model_validate(axes) if axes else None
            for name in (
                "opening_width",
                "opening_height",
                "opening_depth",
                "domain",
                "volume",
                "claimed_record_domain",
                "completion_time",
            ):
                text = getattr(variant, name)
                if text is None:
                    continue
                quote = _quote(text, sources)
                if quote is None:
                    updates[name] = None
                elif name in {"domain", "volume", "claimed_record_domain"} and quote not in branch_evidence:
                    branch_evidence.append(quote)
            updates["timings"] = tuple(timing for timing in variant.timings if _quote(timing.expression, sources))
            updates["evidence"] = tuple(branch_evidence[:64])
            grounded = ExpansionVariant.model_validate(variant.model_dump(exclude={"completions"}) | updates)
            # A label alone states nothing about the door.
            if grounded.model_copy(update={"label": None}) != ExpansionVariant():
                variants.append(grounded)
            evidence.extend(item for item in branch_evidence if item not in evidence)
        raw = _quote(self.raw_description, sources) if self.raw_description else None
        raw_description = raw.text if raw is not None else None
        if self.raw_description is not None and raw is None:
            # Replace a generated summary with actual excerpts, never with new prose.
            excerpts: list[str] = []
            for item in evidence:
                if any(item.text in existing for existing in excerpts):
                    continue
                combined = [existing for existing in excerpts if existing not in item.text] + [item.text]
                if len("\n".join(combined)) <= 10_000:
                    excerpts = combined
            raw_description = "\n".join(excerpts) or None
        if not (raw_description or parameters or variants or evidence):
            return None
        return ExpansionFormulas(
            raw_description=raw_description,
            parameters=tuple(parameters.values()),
            branches=tuple(variants),
            evidence=tuple(evidence[:64]),
        )


_DIMENSION = r"(?:\d+|[^\W\d_])"


def _quote(text: str, sources: Mapping[int, str]) -> ExpansionEvidence | None:
    """Find text in a source, respecting the edges of names and numbers.

    A name must not continue into a longer word, though a coefficient may precede
    it: "n" occurs in "20n" but not in "open". A single-letter name also occurs
    in ASCII size notation such as "nx3" or "3xn". A number must not continue into
    a longer one: "5" occurs in neither "0.5s" nor "2015".
    """
    excerpt = " ".join(text.split())
    if not excerpt:
        return None
    escaped = re.escape(excerpt)
    if re.fullmatch(r"[^\W\d]\w*", excerpt):
        pattern = rf"(?<![^\W\d]){escaped}(?!\w)"
        if len(excerpt) == 1 and excerpt != "x":
            pattern += (
                rf"|(?<!\w)(?:{_DIMENSION}x)+{escaped}(?:x{_DIMENSION})*(?!\w)"
                rf"|(?<!\w){escaped}(?:x{_DIMENSION})+(?!\w)"
            )
    else:
        before = r"(?<![\d.])" if excerpt[0].isdigit() else ""
        after = r"(?!\d|\.\d)" if excerpt[-1].isdigit() else ""
        pattern = f"{before}{escaped}{after}"
    for key, source in sources.items():
        if re.search(pattern, source):
            return ExpansionEvidence(source_message_id=key, text=excerpt)
    return None


def _ground_evidence(
    evidence: list[ExpansionEvidence] | tuple[ExpansionEvidence, ...], sources: Mapping[int, str]
) -> list[ExpansionEvidence]:
    grounded: list[ExpansionEvidence] = []
    for item in evidence:
        if item.source_message_id not in sources:
            continue
        quote = _quote(item.text, {item.source_message_id: sources[item.source_message_id]})
        if quote is not None and quote not in grounded:
            grounded.append(quote)
    return grounded
