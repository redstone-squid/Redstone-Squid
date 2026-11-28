"""A link preview refuses Java UUIDs that would give an account two players or steal another's."""

from uuid import UUID

from squid.core.accounts.domain import LinkPreview
from squid.core.accounts.models import AccountIdentity

JAVA_UUID = UUID("11111111-1111-1111-1111-111111111111")
OTHER_UUID = UUID("22222222-2222-2222-2222-222222222222")


def _preview(*, held_elsewhere: bool = False) -> LinkPreview:
    return LinkPreview(java_uuid=JAVA_UUID, username="Notch", java_uuid_held_elsewhere=held_elsewhere)


def test_a_fresh_link_has_no_conflict() -> None:
    assert _preview().conflict_with(()) is None


def test_relinking_the_same_uuid_is_not_a_conflict() -> None:
    """It is how a renamed player refreshes their name, so it must not be refused."""
    existing = AccountIdentity.java(JAVA_UUID, username="OldName")

    assert _preview(held_elsewhere=True).conflict_with((existing,)) is None


def test_holding_a_different_java_identity_conflicts() -> None:
    existing = AccountIdentity.java(OTHER_UUID, username="Other")

    assert _preview().conflict_with((existing,)) == OTHER_UUID


def test_a_uuid_linked_to_somebody_else_conflicts() -> None:
    assert _preview(held_elsewhere=True).conflict_with(()) == JAVA_UUID


def test_a_uuid_linked_elsewhere_conflicts_even_with_another_identity_held() -> None:
    existing = AccountIdentity.java(OTHER_UUID, username="Other")

    # The caller's own mismatch is reported, because unlinking that is the action they must take.
    assert _preview(held_elsewhere=True).conflict_with((existing,)) == OTHER_UUID


def test_multiple_java_identities_report_the_first_persisted_mismatch() -> None:
    first = AccountIdentity.java(OTHER_UUID, username="Other")
    second_uuid = UUID("00000000-0000-4000-8000-000000000777")
    second = AccountIdentity.java(second_uuid, username="Second")

    assert _preview().conflict_with((first, second)) == OTHER_UUID
