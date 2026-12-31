"""Each decision accepts only the reasons that suit it."""

import pytest

from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Door
from squid.core.conversations.reasons import ReasonChoice, ReasonUse, check_reasons, suggested_reasons
from squid.core.errors import ValidationError


@pytest.mark.parametrize(
    ("choices", "use", "message"),
    [
        ([], ReasonUse.REQUEST_CHANGES, None),
        ([ReasonChoice(code="unknown")], ReasonUse.REJECT, None),
        ([ReasonChoice(code="rules")], ReasonUse.REQUEST_CHANGES, None),
        ([ReasonChoice(code="community_vote")], ReasonUse.REJECT, None),
        ([ReasonChoice(code="rules", fields=["description"])], ReasonUse.REJECT, None),
        ([ReasonChoice(code="details", fields=["no_such_field"])], ReasonUse.REJECT, None),
        ([ReasonChoice(code="details", build_id=3)], ReasonUse.REJECT, None),
        ([ReasonChoice(code="details"), ReasonChoice(code="details")], ReasonUse.REJECT, None),
        ([ReasonChoice(code="media")], ReasonUse.REJECT, None),
        ([ReasonChoice(code="other")], ReasonUse.REJECT, "  "),
    ],
)
def test_unsuitable_reasons_are_refused(choices: list[ReasonChoice], use: ReasonUse, message: str | None) -> None:
    with pytest.raises(ValidationError):
        check_reasons(choices, use, message, category=BuildKind.DOOR)


def test_squid_gives_its_own_reasons_and_staff_point_at_fields() -> None:
    duplicate = ReasonChoice(code="duplicate", build_id=3)
    assert check_reasons([duplicate], ReasonUse.REJECT, None, category=BuildKind.DOOR, system=True) == (duplicate,)
    details = ReasonChoice(code="details", fields=["description", "opening_width"])
    assert check_reasons([details], ReasonUse.REQUEST_CHANGES, None, category=BuildKind.DOOR) == (details,)


def test_a_build_missing_evidence_and_credits_suggests_those_reasons() -> None:
    build = Door(id=1, submission_status=BuildStatus.PENDING, submitter_account_id=1)
    assert suggested_reasons(build, has_schematic=False) == ("missing_evidence", "details")
    assert suggested_reasons(build, has_schematic=True) == ("details",)
