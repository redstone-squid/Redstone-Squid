"""Restriction subsets and value thresholds shared by point and regional record queries."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from itertools import combinations, product

from squid.core.records.application.candidates import CandidateBuild, CandidateTag, serialize_category_value
from squid.core.tags.official import OFFICIAL_TAGS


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
    """Choose at most one threshold per restriction, up to `max_size` restrictions besides trapdoor.

    A door compared by its tile yields only combinations that say it is tileable.
    """
    per_tile = any(group[0].per_tile for group in groups)
    if not per_tile:
        yield ()
    for size in range(1, min(max_size + 1, len(groups)) + 1):
        for selected_groups in combinations(groups, size):
            if per_tile and not any(group[0].per_tile for group in selected_groups):
                continue
            keys = {group[0].stable_key for group in selected_groups}
            if len(keys - {OFFICIAL_TAGS.trapdoor.key}) > max_size:
                continue
            if len(keys & OFFICIAL_TAGS.expansion_keys) > 1:
                continue
            # A stronger tier already says everything the weaker one would add.
            if keys & OFFICIAL_TAGS.broader_keys(keys):
                continue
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
    if any(tag.per_tile for tag in tags.values()) and not any(tag.per_tile for tag in selected):
        return None
    return tuple(selected)
