"""Provider-specific subject formats are validated by the account identity factory."""

from dataclasses import replace
from uuid import UUID

import pytest
from whenever import Instant

from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity

JAVA_UUID = UUID("069a79f4-44e9-4726-a5be-fca90e38aaf5")


@pytest.mark.parametrize(
    ("provider", "subject"),
    [
        (IdentityProvider.DISCORD, "123456789012345678"),
        (IdentityProvider.DISCORD, str(2**63 - 1)),
        (IdentityProvider.BEDROCK, "2535465049322445"),
        (IdentityProvider.BEDROCK, str(2**64 - 1)),
        (IdentityProvider.JAVA, str(JAVA_UUID)),
    ],
)
def test_canonical_subjects_are_accepted(provider: IdentityProvider, subject: str) -> None:
    assert AccountIdentity.for_provider(provider, subject).subject == subject


@pytest.mark.parametrize(
    ("provider", "subject"),
    [
        (IdentityProvider.DISCORD, "0"),
        (IdentityProvider.DISCORD, "-1"),
        (IdentityProvider.DISCORD, "007"),
        (IdentityProvider.DISCORD, str(2**63)),
        (IdentityProvider.DISCORD, "١٢٣"),
        (IdentityProvider.DISCORD, str(JAVA_UUID)),
        (IdentityProvider.BEDROCK, "0"),
        (IdentityProvider.BEDROCK, str(2**64)),
        (IdentityProvider.JAVA, "123"),
        (IdentityProvider.JAVA, ""),
    ],
)
def test_malformed_subjects_are_rejected(provider: IdentityProvider, subject: str) -> None:
    with pytest.raises(ValueError, match=r"subjects must be|XUIDs must be"):
        AccountIdentity.for_provider(provider, subject)


@pytest.mark.parametrize(
    "subject",
    [
        "069A79F4-44E9-4726-A5BE-FCA90E38AAF5",
        "069a79f444e94726a5befca90e38aaf5",
        "{069a79f4-44e9-4726-a5be-fca90e38aaf5}",
    ],
)
def test_java_subjects_normalize_to_canonical_form(subject: str) -> None:
    """Uppercase, unhyphenated, and braced UUIDs are the same identity, not three."""
    assert AccountIdentity.for_provider(IdentityProvider.JAVA, subject).subject == str(JAVA_UUID)


def test_every_provider_has_an_arm() -> None:
    """Require a valid sample and a factory result for every provider in the enum."""
    samples = {
        IdentityProvider.DISCORD: "1",
        IdentityProvider.JAVA: str(JAVA_UUID),
        IdentityProvider.BEDROCK: "1",
    }
    for provider in IdentityProvider:
        assert provider in samples, f"{provider} has no sample subject; does it have a `for_provider` arm?"
        assert AccountIdentity.for_provider(provider, samples[provider]).provider is provider


def test_typed_conveniences_delegate_to_for_provider() -> None:
    discord = AccountIdentity.discord(7)
    bedrock = AccountIdentity.bedrock(7, gamertag="Builder")
    java = AccountIdentity.java(JAVA_UUID, username="Notch")
    assert (discord.provider, discord.subject) == (IdentityProvider.DISCORD, "7")
    assert (bedrock.provider, bedrock.subject, bedrock.display_name) == (IdentityProvider.BEDROCK, "7", "Builder")
    assert (java.provider, java.subject, java.display_name) == (IdentityProvider.JAVA, str(JAVA_UUID), "Notch")


def test_account_returns_every_provider_identity_and_selects_exact_subject() -> None:
    first = replace(AccountIdentity.discord(7), id=11)
    java = replace(AccountIdentity.java(JAVA_UUID), id=12)
    second = replace(AccountIdentity.discord(8), id=13)
    account = Account(identities=(first, java, second))

    assert account.identities_for(IdentityProvider.DISCORD) == (first, second)
    assert account.identity_for(IdentityProvider.DISCORD, "8") == second
    assert account.identity_for(IdentityProvider.DISCORD, "9") is None


def test_most_recent_identity_selector_is_explicit_and_deterministic() -> None:
    earlier = replace(AccountIdentity.discord(7, verified_at=Instant.parse_iso("2026-08-01T00:00:00Z")), id=11)
    newest_first = replace(AccountIdentity.discord(8, verified_at=Instant.parse_iso("2026-08-02T00:00:00Z")), id=12)
    newest_last = replace(AccountIdentity.discord(9, verified_at=Instant.parse_iso("2026-08-02T00:00:00Z")), id=13)
    account = Account(identities=(earlier, newest_first, newest_last))

    assert account.most_recent_identity_for(IdentityProvider.DISCORD) == newest_last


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
