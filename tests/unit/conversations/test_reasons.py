"""Each decision accepts only the reasons that suit it."""

import pytest

from squid.core.builds.domain import BuildCategory
from squid.core.conversations.reasons import ReasonChoice, ReasonUse, check_reasons
from squid.core.errors import ValidationError


@pytest.mark.parametrize(
    ("choices", "use", "message"),
    [
        ([], ReasonUse.REQUEST_CHANGES, None),
        ([ReasonChoice(code="unknown")], ReasonUse.REJECT, None),
        ([ReasonChoice(code="conduct")], ReasonUse.REQUEST_CHANGES, None),
        ([ReasonChoice(code="community_vote")], ReasonUse.REJECT, None),
        ([ReasonChoice(code="rules", fields=("description",))], ReasonUse.REJECT, None),
        ([ReasonChoice(code="incomplete", fields=("no_such_field",))], ReasonUse.REJECT, None),
        ([ReasonChoice(code="incomplete", build_id=3)], ReasonUse.REJECT, None),
        ([ReasonChoice(code="media"), ReasonChoice(code="media")], ReasonUse.REJECT, None),
        ([ReasonChoice(code="other")], ReasonUse.REJECT, "  "),
    ],
)
def test_unsuitable_reasons_are_refused(choices: list[ReasonChoice], use: ReasonUse, message: str | None) -> None:
    with pytest.raises(ValidationError):
        check_reasons(choices, use, message, category=BuildCategory.DOOR)


def test_squid_gives_its_own_reasons_and_staff_point_at_fields() -> None:
    duplicate = ReasonChoice(code="duplicate", build_id=3)
    assert check_reasons([duplicate], ReasonUse.REJECT, None, category=BuildCategory.DOOR, system=True) == (duplicate,)
    incomplete = ReasonChoice(code="incomplete", fields=("description", "opening_width"))
    assert check_reasons([incomplete], ReasonUse.REQUEST_CHANGES, None, category=BuildCategory.DOOR) == (incomplete,)
