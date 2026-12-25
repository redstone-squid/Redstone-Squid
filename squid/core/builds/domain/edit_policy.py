"""Authorization outcomes for changes to saved build facts."""

from collections.abc import Set
from enum import StrEnum

from squid.core.builds.domain.models import BuildStatus


class BuildEditDecision(StrEnum):
    DIRECT = "direct"
    REVIEW = "review"
    DENY = "deny"


_MAINTAINER_DIRECT = frozenset(
    {"display_name", "description", "showcase_tags", "new_community_tags", "details_verified"}
)


def decide_build_edit(
    fields: Set[str],
    *,
    status: BuildStatus | None,
    is_maintainer: bool,
    is_moderator: bool,
    may_reclassify: bool = False,
) -> BuildEditDecision:
    """Require review for maintainer changes to published build facts beyond presentation fields.

    Maintainers can propose credits on a published build, but not change them while it is pending.
    Moderators who may not reclassify builds can still propose another category.
    """
    may_propose = is_moderator or (
        is_maintainer and "extra_info" not in fields and ("credits" not in fields or status is BuildStatus.APPROVED)
    )
    if "category" in fields and not may_reclassify:
        if may_propose and status is BuildStatus.APPROVED:
            return BuildEditDecision.REVIEW
        return BuildEditDecision.DENY
    if is_moderator:
        return BuildEditDecision.DIRECT
    if not may_propose:
        return BuildEditDecision.DENY
    if "record_eligible" in fields:
        return BuildEditDecision.REVIEW
    if status is BuildStatus.PENDING or fields <= _MAINTAINER_DIRECT:
        return BuildEditDecision.DIRECT
    return BuildEditDecision.REVIEW


class BuildEditMode(StrEnum):
    """Actions offered before the editor knows which fields will change."""

    DIRECT = "direct"
    FIELD_DEPENDENT = "field_dependent"
    PROPOSE = "propose"
    UNAVAILABLE = "unavailable"

    @classmethod
    def for_build(
        cls, *, may_submit: bool, is_maintainer: bool, is_moderator: bool, status: BuildStatus | None
    ) -> BuildEditMode:
        if not may_submit:
            return cls.UNAVAILABLE
        if is_moderator:
            return cls.DIRECT
        if is_maintainer:
            return cls.FIELD_DEPENDENT
        return cls.PROPOSE if status is BuildStatus.APPROVED else cls.UNAVAILABLE
