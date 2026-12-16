"""Attribution retains provider boundaries, source evidence, and observed names."""

from dataclasses import replace
from uuid import uuid4

import pytest

from squid.core.builds.domain.credits import (
    Credit,
    CreditAttribution,
    CreditKind,
    CreditRole,
    creator_names,
    name_credits,
    restore_credits,
)
from squid.core.errors import ValidationError
from squid.core.submissions.application.credit_text import format_credit, parse_credit_lines


def test_same_name_keeps_distinct_provider_references() -> None:
    generic = Credit(name="Alex")
    discord = Credit(name="Alex", kind=CreditKind.DISCORD, subject="123", username="alex.chat")
    minecraft = Credit(name="Alex", kind=CreditKind.MINECRAFT_JAVA, username="Alex")

    assert len({generic, discord, minecraft}) == 3
    assert all(Credit.from_json(item.to_json()) == item for item in (generic, discord, minecraft))


def test_names_remain_untyped_and_preserve_spelling_and_roles() -> None:
    credits = name_credits(["_Reds_XD", "Tưởng", "_Reds_XD"], legacy=True)
    credits.append(Credit(name="Alex", role=CreditRole.LAYOUT))

    assert creator_names(credits) == ["_Reds_XD", "Tưởng"]
    assert credits[0].attribution is CreditAttribution.LEGACY
    assert credits[0].kind is CreditKind.NAME


def test_display_role_round_trips_without_changing_primary_attribution() -> None:
    credit = Credit(name="Alex", role=CreditRole.CONTRIBUTOR, display_role=" ROM programming ")

    assert Credit.from_json(credit.to_json()) == credit
    assert parse_credit_lines(format_credit(credit)) == [credit]
    assert credit.display_role == "ROM programming"
    assert creator_names([credit]) == []


def test_sender_default_preserves_discord_subject_and_source() -> None:
    credit = Credit(
        name="A nickname",
        username="some.user",
        kind=CreditKind.DISCORD,
        subject="123",
        attribution=CreditAttribution.ASSUMED_SENDER,
        source_message_id=456,
    )

    assert Credit.from_json(credit.to_json()) == credit
    assert credit.username == "some.user"


@pytest.mark.parametrize("subject", ["0", "-1", "someone", "1.5"])
def test_invalid_discord_subjects_are_rejected(subject: str) -> None:
    with pytest.raises(ValidationError):
        Credit(name="Alex", kind=CreditKind.DISCORD, subject=subject)


def test_generic_label_cannot_be_promoted_to_a_verified_provider_identity() -> None:
    with pytest.raises(ValidationError):
        Credit(name="Alex", subject="123")
    with pytest.raises(ValidationError):
        Credit(name="Alex", username="alex")
    with pytest.raises(ValidationError):
        Credit(name="Alex", attribution=CreditAttribution.ASSUMED_SENDER)


def test_a_public_credit_comes_back_with_its_identity_and_edited_role() -> None:
    stored = Credit(
        name="Alice",
        kind=CreditKind.DISCORD,
        subject="42",
        attribution=CreditAttribution.ASSUMED_SENDER,
        source_message_id=1361841520314945819,
        credit_id=uuid4(),
    )
    answer = stored.public().to_json()
    assert answer["source_message_id"] == "1361841520314945819"
    # Drafts saved before IDs were strings hold the number a browser rounded.
    public = Credit.from_json(answer | {"source_message_id": 1361841520314945800})
    assert public.subject is None

    edited = replace(public, role=CreditRole.DESIGNER)
    renamed = replace(public, name="Alicia")
    relinked = replace(stored, subject="43")

    assert restore_credits([edited, renamed, relinked], [stored]) == (
        replace(stored, role=CreditRole.DESIGNER),
        replace(renamed, source_message_id=stored.source_message_id),
        relinked,
    )
