"""Attribution retains provider boundaries, source evidence, and observed names."""

from dataclasses import replace
from uuid import uuid4

import pytest

from squid.core.builds.domain.credits import (
    Credit,
    CreditAttribution,
    CreditedName,
    CreditKind,
    CreditRole,
    NoOne,
    ProviderIdentity,
    creator_names,
    name_credits,
    read_creditee,
    restore_credits,
)
from squid.core.errors import ValidationError
from squid.core.submissions.application.credit_text import format_credit, parse_credit_lines


def test_same_name_keeps_distinct_provider_references() -> None:
    generic = Credit(who=CreditedName("Alex"))
    discord = Credit(who=ProviderIdentity(kind=CreditKind.DISCORD, name="Alex", username="alex.chat", subject="123"))
    minecraft = Credit(who=ProviderIdentity(kind=CreditKind.MINECRAFT_JAVA, name="Alex", username="Alex"))

    assert len({generic, discord, minecraft}) == 3
    assert all(Credit.from_json(item.to_json()) == item for item in (generic, discord, minecraft))


def test_names_remain_untyped_and_preserve_spelling_and_roles() -> None:
    credits = name_credits(["_Reds_XD", "Tưởng", "_Reds_XD"], legacy=True)
    credits.append(Credit(who=CreditedName("Alex"), role=CreditRole.LAYOUT))

    assert creator_names(credits) == ["_Reds_XD", "Tưởng"]
    assert credits[0].attribution is CreditAttribution.LEGACY
    assert credits[0].kind is CreditKind.NAME


def test_display_role_round_trips_without_changing_primary_attribution() -> None:
    credit = Credit(who=CreditedName("Alex"), role=CreditRole.CONTRIBUTOR, display_role=" ROM programming ")

    assert Credit.from_json(credit.to_json()) == credit
    assert parse_credit_lines(format_credit(credit)) == [credit]
    assert credit.display_role == "ROM programming"
    assert creator_names([credit]) == []


def test_sender_default_preserves_discord_subject_and_source() -> None:
    credit = Credit(
        who=ProviderIdentity(kind=CreditKind.DISCORD, name="A nickname", username="some.user", subject="123"),
        attribution=CreditAttribution.ASSUMED_SENDER,
        source_message_id=456,
    )

    assert Credit.from_json(credit.to_json()) == credit


@pytest.mark.parametrize("subject", ["0", "-1", "someone", "1.5"])
def test_invalid_discord_subjects_are_rejected(subject: str) -> None:
    with pytest.raises(ValidationError):
        Credit(who=ProviderIdentity(kind=CreditKind.DISCORD, name="Alex", subject=subject))


def test_generic_label_cannot_be_promoted_to_a_verified_provider_identity() -> None:
    with pytest.raises(ValidationError):
        read_creditee(CreditKind.NAME, "Alex", subject="123")
    with pytest.raises(ValidationError):
        ProviderIdentity(kind=CreditKind.NAME, name="Alex", username="alex")
    with pytest.raises(ValidationError):
        Credit(who=CreditedName("Alex"), attribution=CreditAttribution.ASSUMED_SENDER)


def test_a_public_credit_comes_back_with_its_identity_and_edited_role() -> None:
    stored = Credit(
        who=ProviderIdentity(kind=CreditKind.DISCORD, name="Alice", subject="42"),
        attribution=CreditAttribution.ASSUMED_SENDER,
        source_message_id=1361841520314945819,
        credit_id=uuid4(),
    )
    answer = stored.public().to_json()
    assert answer["source_message_id"] == "1361841520314945819"
    # Drafts from when IDs were numbers hold the one a browser rounded.
    public = Credit.from_json(answer | {"source_message_id": "1361841520314945800"})
    assert public.who == ProviderIdentity(kind=CreditKind.DISCORD, name="Alice")

    edited = replace(public, role=CreditRole.DESIGNER)
    renamed = replace(public, who=ProviderIdentity(kind=CreditKind.DISCORD, name="Alicia"))
    relinked = replace(stored, who=ProviderIdentity(kind=CreditKind.DISCORD, name="Alice", subject="43"))

    assert restore_credits([edited, renamed, relinked], [stored]) == (
        replace(stored, role=CreditRole.DESIGNER),
        replace(renamed, source_message_id=stored.source_message_id),
        relinked,
    )


def test_a_credit_to_no_one_round_trips_and_takes_in_deleted_discord_accounts() -> None:
    unknown = Credit(who=NoOne(CreditKind.UNKNOWN), role=CreditRole.DESIGNER)
    deleted = read_creditee(CreditKind.DISCORD, "Deleted User", username="Deleted User", subject="456226577798135808")

    assert deleted == unknown.who
    assert Credit.from_json(unknown.to_json()) == unknown
    assert parse_credit_lines(format_credit(unknown)) == [unknown]
    with pytest.raises(ValidationError):
        Credit(who=NoOne(CreditKind.COMMON), proposed_account_id=uuid4())
