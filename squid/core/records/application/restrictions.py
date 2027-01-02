"""Restriction subsets and value limits shared by point and regional record queries."""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from functools import reduce
from itertools import combinations, product
from operator import and_

from squid.core.builds.domain.models import BuildKind
from squid.core.records.application.candidates import CandidateBuild, CandidateTag, serialize_category_value
from squid.core.tags.official import OFFICIAL_TAGS


def observed_limits(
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
    limits: dict[int, tuple[Decimal | str | bool, ...]],
) -> tuple[tuple[CandidateTag, ...], ...]:
    groups: list[tuple[CandidateTag, ...]] = []
    for tag in sorted(source.restrictions, key=lambda item: item.id):
        if tag.assigned_value is None:
            groups.append((tag,))
            continue
        if tag.record_operator is None:
            continue
        eligible = tuple(
            replace(tag, category_value=limit) for limit in limits.get(tag.id, ()) if _satisfies(tag, limit)
        )
        if eligible:
            groups.append(eligible)
    return tuple(groups)


def restriction_combinations(
    groups: tuple[tuple[CandidateTag, ...], ...],
    *,
    kind: BuildKind,
    max_size: int,
) -> Iterable[tuple[CandidateTag, ...]]:
    """Choose at most one limit per restriction, up to `max_size` restrictions besides trapdoor.

    A door compared by its tile yields only combinations that say it is tileable.
    """
    per_tile = any(group[0].per_tile for group in groups)
    if not per_tile:
        yield ()
    for size in range(1, min(max_size + 1, len(groups)) + 1):
        for selected_groups in combinations(groups, size):
            if per_tile and not any(group[0].per_tile for group in selected_groups):
                continue
            if can_combine([group[0] for group in selected_groups], kind=kind, max_size=max_size):
                yield from product(*selected_groups)


def can_combine(tags: Iterable[CandidateTag], *, kind: BuildKind, max_size: int) -> bool:
    """Whether a generated category of `kind` may ask for all of `tags`: at most `max_size` besides trapdoor, none redundant."""
    keys = {tag.stable_key for tag in tags}
    return (
        len(keys - {OFFICIAL_TAGS.trapdoor.key}) <= max_size
        and len(keys & OFFICIAL_TAGS.expansion_keys) <= 1
        # An implied restriction adds nothing.
        and not keys & OFFICIAL_TAGS.implied_keys(keys, kind)
    )


def decisive_combinations(
    groups: tuple[tuple[CandidateTag, ...], ...],
    rivals: Sequence[CandidateBuild],
    *,
    kind: BuildKind,
    max_size: int,
) -> Iterable[tuple[CandidateTag, ...]]:
    """Choose restrictions as `restriction_combinations` does, where each one rules out some of `rivals`.

    A restriction that rules out nobody leaves the result as it was, and so it does beside any
    others. Skipping those early matters for builds with 20 restrictions, which have 400,000
    combinations and few that differ.
    """
    # Every combination of a door compared by its tile needs the tile's restriction, so those start with it.
    groups = tuple(sorted(groups, key=lambda group: not group[0].per_tile))
    per_tile = bool(groups) and groups[0][0].per_tile
    # Doors compared by their tile only compete where the category says so.
    rivals = [rival for rival in rivals if per_tile or not rival.per_tile]
    tags = [{tag.id: tag for tag in rival.restrictions} for rival in rivals]
    meeting = [
        [sum(1 << i for i, own in enumerate(tags) if qualifies(own.get(choice.id), choice)) for choice in group]
        for group in groups
    ]
    everyone = (1 << len(rivals)) - 1
    if not per_tile:
        yield ()
    # Each entry has the next group to choose from, the choices, and the rivals that meet each choice.
    level: list[tuple[int, tuple[CandidateTag, ...], tuple[int, ...]]] = [(0, (), ())]
    while level:
        longer: list[tuple[int, tuple[CandidateTag, ...], tuple[int, ...]]] = []
        for start, selected, met in level:
            for index in range(start, len(groups)):
                group = groups[index]
                if per_tile and not selected and not group[0].per_tile:
                    break
                if not can_combine((*selected, group[0]), kind=kind, max_size=max_size):
                    continue
                for choice, meets in zip(group, meeting[index], strict=True):
                    combination, masks = (*selected, choice), (*met, meets)
                    if all(
                        # A door compared by its tile can't do without that restriction.
                        (per_tile and sum(tag.per_tile for tag in combination) == 1 and combination[i].per_tile)
                        or reduce(and_, masks[:i] + masks[i + 1 :], everyone) & ~masks[i]
                        for i in range(len(masks))
                    ):
                        yield tuple(sorted(combination, key=lambda tag: tag.id))
                        longer.append((index + 1, combination, masks))
        level = longer


def qualifies(tag: CandidateTag | None, choice: CandidateTag) -> bool:
    """Whether a build with `tag` qualifies for a category with `choice`."""
    if tag is None:
        return False
    if choice.category_value is None:
        return tag.assigned_value is None
    return tag.record_operator == choice.record_operator and _satisfies(tag, choice.category_value)


def _satisfies(tag: CandidateTag, limit: Decimal | str | bool) -> bool:
    assigned = tag.assigned_value
    if assigned is None:
        return False
    if tag.record_operator == "exact":
        return assigned == limit
    if not isinstance(assigned, Decimal) or not isinstance(limit, Decimal):
        return False
    if tag.record_operator == "at_most":
        return assigned <= limit
    if tag.record_operator == "at_least":
        return assigned >= limit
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
    # An incompatible limit type cannot match this tag. In particular,
    # nonfinite decimals must never reach ordered comparisons.
    if tag.value_type == "numeric":
        try:
            number = Decimal(value)
        except InvalidOperation:
            return None
        # Bound rendered limits as well as input length: a short exponent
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
    """Select the requested restrictions at their category limits, if the build qualifies."""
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
        limit = _coerce_category_value(tag, raw_value)
        if limit is None or tag.record_operator != operator or not _satisfies(tag, limit):
            return None
        selected.append(replace(tag, category_value=limit))
    if any(tag.per_tile for tag in tags.values()) and not any(tag.per_tile for tag in selected):
        return None
    return tuple(selected)
