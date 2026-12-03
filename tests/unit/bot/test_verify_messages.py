"""Render Minecraft identity link and refresh results, and claimant labels."""

from uuid import UUID

import pytest
from whenever import Instant

from squid.bot.accounts.presentation import link_message, refresh_message
from squid.bot.accounts.profile_render import present_claimant
from squid.core.accounts.application.presentation import claimant_label
from squid.core.accounts.domain import ClaimStatus, IdentityRefresh
from squid.core.accounts.models import Account, AccountIdentity, AliasClaim
from squid.core.actors import ActingContext
from squid.core.suggestions.domain import SuggestionRequest
from squid.core.suggestions.infrastructure.providers.records import AliasClaimProvider
from squid_i18n import NEUTRAL, discord_text, resolve_text
from squid_ui.content.text import source_text

JAVA_UUID = UUID("11111111-1111-1111-1111-111111111111")
OTHER_UUID = UUID("22222222-2222-2222-2222-222222222222")
NOW = Instant.from_utc(2026, 8, 16)


def _refresh(**overrides: object) -> IdentityRefresh:
    defaults: dict[str, object] = {
        "account_id": 1,
        "java_uuid": JAVA_UUID,
        "current_name": "NewName",
        "previous_name": "OldName",
    }
    return IdentityRefresh(**(defaults | overrides))  # type: ignore[arg-type]


def test_unchanged_name_says_nothing_changed() -> None:
    message = refresh_message(_refresh(current_name="Steve", previous_name="Steve"))

    assert "still **Steve**" in source_text(message)
    assert "changed from" not in source_text(message)


def test_rename_names_both_the_old_and_new_name() -> None:
    message = refresh_message(_refresh())

    assert "**OldName**" in source_text(message)
    assert "**NewName**" in source_text(message)


def test_a_link_names_the_account_it_linked() -> None:
    message = link_message(_refresh(current_name="Notch", previous_name=None))

    assert "linked to **Notch**" in source_text(message)
    # Not the refresh headline: a first link never "changed" or "stayed the same".
    assert "still" not in source_text(message)
    assert "changed from" not in source_text(message)


def _claim(claimant: Account | None) -> AliasClaim:
    return AliasClaim(
        id=7,
        alias_id=9,
        alias_name="Notch",
        account_id=42,
        status=ClaimStatus.PENDING,
        created_at=NOW,
        claimant=claimant,
    )


def test_a_claimant_with_discord_is_shown_as_a_mention() -> None:
    """A Discord mention gives the reviewer a clickable identity."""
    claim = _claim(Account(identities=(AccountIdentity.discord(555),), consent=None, id=42, created_at=NOW))

    assert discord_text(resolve_text(present_claimant(claim), NEUTRAL)) == "<@555>"


def test_a_claimant_without_discord_falls_back_to_the_java_name() -> None:
    claim = _claim(
        Account(identities=(AccountIdentity.java(JAVA_UUID, username="Notch"),), consent=None, id=42, created_at=NOW)
    )

    assert present_claimant(claim) == "Notch"


def test_a_claimant_with_only_a_public_creator_is_named_by_it() -> None:
    creator = UUID("33333333-3333-3333-3333-333333333333")
    claim = _claim(Account(identities=(), consent=None, id=42, created_at=NOW, public_account_id=creator))

    presented = source_text(present_claimant(claim))

    assert str(creator) in presented
    assert "42" not in presented


def test_the_internal_id_is_last_and_labelled_as_a_diagnostic() -> None:
    """It identifies a row rather than a person, so it must not read like a name."""
    presented = source_text(present_claimant(_claim(None)))

    assert "42" in presented
    assert "unidentified" in presented


def test_the_autocomplete_prefers_a_readable_name_over_a_snowflake() -> None:
    """The canonical presenter disables mentions where Discord would render their raw syntax."""
    java_only = _claim(
        Account(identities=(AccountIdentity.java(JAVA_UUID, username="Notch"),), consent=None, id=42, created_at=NOW)
    )
    with_discord = _claim(
        Account(
            identities=(AccountIdentity.discord(555), AccountIdentity.java(JAVA_UUID, username="Notch")),
            consent=None,
            id=42,
            created_at=NOW,
        )
    )

    assert claimant_label(java_only) == "Notch"
    assert claimant_label(with_discord) == "Notch"
    assert claimant_label(_claim(None)) == present_claimant(_claim(None), mention=False)


def test_shared_claimant_labels_preserve_long_names() -> None:
    long_name = "N" * 250
    claim = _claim(
        Account(identities=(AccountIdentity.java(JAVA_UUID, username=long_name),), consent=None, id=42, created_at=NOW)
    )

    assert claimant_label(claim) == long_name


@pytest.mark.parametrize("java_name", [None, "N" * 250])
async def test_registered_claim_provider_uses_full_plain_labels(java_name: str | None) -> None:
    identity = (
        AccountIdentity.discord(555) if java_name is None else AccountIdentity.java(JAVA_UUID, username=java_name)
    )
    claim = _claim(Account(identities=(identity,), consent=None, id=42, created_at=NOW, public_account_id=OTHER_UUID))

    class Claims:
        async def pending_alias_claims(
            self, *, context: ActingContext, with_claimants: bool = False
        ) -> tuple[AliasClaim, ...]:
            assert with_claimants
            return (claim,)

    (candidate,) = await AliasClaimProvider(Claims()).candidates(SuggestionRequest(source="alias_claims_pending"))

    # A public creator ID takes precedence over a Discord identity when no Java name is available.
    assert candidate.suggestion.description == (f"creator {OTHER_UUID}" if java_name is None else java_name)


# Account-panel unlink interactions are covered in ``test_account_panel.py``.
