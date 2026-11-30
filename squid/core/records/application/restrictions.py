"""Restriction subsets and value thresholds shared by point and regional competitions."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from itertools import combinations, product

from squid.core.errors import DataIntegrityError
from squid.core.i18n import tr
from squid.core.records.application.models import CandidateBuild, CandidateTag
from squid.core.records.domain import BuildKind
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.versions.domain import Edition


def observed_thresholds(
    candidates: Sequence[CandidateBuild],
) -> dict[int, tuple[Decimal | str | bool, ...]]:
    values: dict[int, set[Decimal | str | bool]] = defaultdict(set)
    for source in candidates:
        for tag in source.restrictions:
            if tag.assigned_value is not None and tag.record_operator is not None:
                values[tag.id].add(tag.assigned_value)
    return {
        tag_id: tuple(sorted(tag_values, key=lambda value: (type(value).__name__, str(value))))
        for tag_id, tag_values in values.items()
    }


def restriction_choice_groups(
    source: CandidateBuild,
    thresholds: dict[int, tuple[Decimal | str | bool, ...]],
) -> tuple[tuple[CandidateTag, ...], ...]:
    groups: list[tuple[CandidateTag, ...]] = []
    for tag in sorted(source.restrictions, key=lambda item: item.id):
        if tag.assigned_value is None:
            groups.append((tag,))
            continue
        if tag.record_operator is None:
            continue
        eligible = tuple(
            replace(tag, category_value=threshold)
            for threshold in thresholds.get(tag.id, ())
            if _satisfies(tag, threshold)
        )
        if eligible:
            groups.append(eligible)
    return tuple(groups)


def restriction_combinations(
    groups: tuple[tuple[CandidateTag, ...], ...],
    *,
    max_size: int,
) -> Iterable[tuple[CandidateTag, ...]]:
    """Choose at most one threshold per restriction, up to `max_size` restrictions."""
    yield ()
    for size in range(1, min(max_size, len(groups)) + 1):
        for selected_groups in combinations(groups, size):
            yield from product(*selected_groups)


def _satisfies(tag: CandidateTag, threshold: Decimal | str | bool) -> bool:
    assigned = tag.assigned_value
    if assigned is None:
        return False
    if tag.record_operator == "exact":
        return assigned == threshold
    if not isinstance(assigned, Decimal) or not isinstance(threshold, Decimal):
        return False
    if tag.record_operator == "at_most":
        return assigned <= threshold
    if tag.record_operator == "at_least":
        return assigned >= threshold
    return False


def category_identity(
    kind: BuildKind,
    base_key: str,
    restrictions: Sequence[CandidateTag],
    edition: Edition,
) -> CategoryIdentity:
    return CategoryIdentity(
        kind, base_key, tuple(sorted(tag.id for tag in restrictions)), restriction_values(restrictions), edition
    )


def restriction_values(restrictions: Sequence[CandidateTag]) -> tuple[tuple[int, str, str], ...]:
    return tuple(
        sorted(
            (
                tag.id,
                tag.record_operator or "exact",
                serialize_category_value(tag.category_value),
            )
            for tag in restrictions
            if tag.category_value is not None
        )
    )


def serialize_category_value(value: Decimal | str | bool | None) -> str:
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, str):
        return value
    msg = tr(
        t"records-parameterized-record-restriction = Parameterized record restriction is missing a category value."
    )
    raise DataIntegrityError(msg)


def _coerce_category_value(tag: CandidateTag, value: str) -> Decimal | str | bool | None:
    # An incompatible threshold type cannot match this tag. In particular,
    # nonfinite decimals must never reach ordered comparisons.
    if tag.value_type == "numeric":
        try:
            number = Decimal(value)
        except InvalidOperation:
            return None
        # Bound rendered thresholds as well as input length: a short exponent
        # such as 1e999999 must not produce an enormous category title.
        return number if number.is_finite() and -128 <= number.adjusted() <= 128 else None
    if tag.value_type == "boolean":
        return value == "true" if value in {"true", "false"} else None
    return value


def matching_restrictions(
    tags: dict[int, CandidateTag],
    ids: Iterable[int],
    values: Mapping[int, tuple[str, str]],
) -> tuple[CandidateTag, ...] | None:
    """Select the requested restrictions at their category thresholds, if the build qualifies."""
    selected: list[CandidateTag] = []
    for tag_id in ids:
        tag = tags.get(tag_id)
        if tag is None:
            return None
        requested = values.get(tag_id)
        if requested is None:
            if tag.assigned_value is not None:
                return None
            selected.append(tag)
            continue
        operator, raw_value = requested
        threshold = _coerce_category_value(tag, raw_value)
        if threshold is None or tag.record_operator != operator or not _satisfies(tag, threshold):
            return None
        selected.append(replace(tag, category_value=threshold))
    return tuple(selected)
