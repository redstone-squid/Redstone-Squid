"""Provider-specific subject formats are validated by the account identity factory."""

from dataclasses import replace
from uuid import UUID

import pytest

from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity

JAVA_UUID = UUID("069a79f4-44e9-4726-a5be-fca90e38aaf5")


@pytest.mark.parametrize(
    ("provider", "subject"),
    [
        (IdentityProvider.DISCORD, "123456789012345678"),
        (IdentityProvider.BEDROCK, "2535465049322445"),
        (IdentityProvider.JAVA, str(JAVA_UUID)),
    ],
)
def test_canonical_subjects_are_accepted(provider: IdentityProvider, subject: str) -> None:
    assert AccountIdentity.for_provider(provider, subject).subject == subject


@pytest.mark.parametrize(
    ("provider", "subject"),
    [(IdentityProvider.DISCORD, "007"), (IdentityProvider.BEDROCK, str(2**64)), (IdentityProvider.JAVA, "123")],
)
def test_malformed_subjects_are_rejected(provider: IdentityProvider, subject: str) -> None:
    with pytest.raises(ValueError, match=r"subjects must be|XUIDs must be"):
        AccountIdentity.for_provider(provider, subject)


def test_only_the_last_sign_in_identity_cannot_be_unlinked() -> None:
    discord = replace(AccountIdentity.discord(7), id=11)
    java = replace(AccountIdentity.java(JAVA_UUID), id=12)
    second = replace(AccountIdentity.discord(8), id=13)

    assert not Account(identities=(discord, java)).can_unlink(11)
    assert Account(identities=(discord, java)).can_unlink(12)
    assert Account(identities=(discord, java, second)).can_unlink(11)
    # An account that cannot sign in still keeps one identity.
    assert not Account(identities=(java,)).can_unlink(12)
    assert not Account(identities=(discord,)).can_unlink(99)
