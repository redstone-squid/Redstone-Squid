"""Account application service tests."""

from functools import partial
from uuid import UUID

import pytest

from squid.core.accounts.application.ports import VerificationLinkResult
from squid.core.accounts.application.services import VERIFICATION_MAX_CONSECUTIVE_FAILURES
from squid.core.accounts.domain import (
    MERGE_TICKET_TTL_SECONDS,
    PRIVACY_NOTICE_VERSION,
    AccountMerge,
    CreditPreview,
    CreditRetention,
    IdentityProvider,
    IdentityRefresh,
    LinkPreview,
    PrivacyNoticeReceipt,
    ProfileUpdate,
    RecentAccountProof,
)
from squid.core.accounts.errors import (
    AccountAlreadyLinkedError,
    InvalidMergeCodeError,
    InvalidMergeProofError,
    InvalidVerificationCodeError,
    LinkReservationExpiredError,
    MergeOfferNotFoundError,
    RecentSignInRequiredError,
    StaleConsentNoticeError,
    VerificationAttemptsExhaustedError,
)
from squid.core.accounts.models import (
    Account,
    CreatorAlias,
)
from squid.core.actors import ActingContext, AnonymousActor, UserActor
from tests.support.accounts import NOW, FakeAccountRepository, InMemoryAccountService

JAVA_UUID = UUID("11111111-1111-1111-1111-111111111111")
OTHER_JAVA_UUID = UUID("22222222-2222-2222-2222-222222222222")
CONSENT = PrivacyNoticeReceipt(PRIVACY_NOTICE_VERSION, NOW)
ATTEMPT = (IdentityProvider.DISCORD, "123")


async def test_discord_login_creates_an_account_without_making_discord_primary() -> None:
    repository = FakeAccountRepository()

    account = await InMemoryAccountService(repository).get_or_create_identity(IdentityProvider.DISCORD, "123")

    (identity,) = account.identities_for(IdentityProvider.DISCORD)
    assert (identity.id, identity.subject, identity.verified_at) == (1, "123", NOW)
    assert account.identities_for(IdentityProvider.JAVA) == ()


def _linked(account: Account) -> VerificationLinkResult:
    """Build a scripted successful link result with its corresponding identity refresh."""
    assert account.id is not None
    return VerificationLinkResult(
        account=account,
        refresh=IdentityRefresh(account_id=account.id, java_uuid=JAVA_UUID, current_name="Player"),
    )


def _preview(**overrides: object) -> LinkPreview:
    defaults: dict[str, object] = {"java_uuid": JAVA_UUID, "username": "Player"}
    return LinkPreview(**(defaults | overrides))  # type: ignore[arg-type]


async def test_a_bad_code_fails_at_reservation_before_any_prompt() -> None:
    repository = FakeAccountRepository()

    with pytest.raises(InvalidVerificationCodeError):
        await InMemoryAccountService(repository, actor=UserActor(discord_user_id=123)).reserve_minecraft_link("bad")

    # An invalid reservation consumes a verification attempt.
    assert repository.failures[ATTEMPT] == 1


async def test_reserving_returns_the_preview_the_prompt_needs() -> None:
    repository = FakeAccountRepository()
    credit = CreditPreview(name="Player", build_count=12)
    repository.reservable["good"] = _preview(credit=credit)

    reservation = await InMemoryAccountService(repository, actor=UserActor(discord_user_id=123)).reserve_minecraft_link(
        "good"
    )

    assert reservation.preview.username == "Player"
    assert reservation.preview.credit == credit
    assert reservation.preview.credit is not None
    assert not reservation.preview.credit.is_contested
    assert reservation.token


async def test_reserving_a_conflicting_player_releases_the_code() -> None:
    repository = FakeAccountRepository()
    account = repository.seed_account(123, consent=CONSENT, java_uuid=OTHER_JAVA_UUID)
    repository.reservable["good"] = _preview()

    with pytest.raises(AccountAlreadyLinkedError):
        await InMemoryAccountService(repository, actor=UserActor(account_id=account.id)).reserve_minecraft_link("good")

    assert repository.reservations == set()


async def test_linking_refuses_consent_to_an_outdated_notice() -> None:
    repository = FakeAccountRepository()
    account = repository.seed_account(123, consent=CONSENT)

    with pytest.raises(StaleConsentNoticeError):
        await InMemoryAccountService(repository, actor=UserActor(account_id=account.id)).link_minecraft_account(
            "valid", consent=PrivacyNoticeReceipt("2000-01-01", NOW)
        )


async def test_a_lapsed_reservation_is_not_reported_as_a_bad_code() -> None:
    """An expired reservation should ask the caller to restart confirmation, not replace a valid code."""
    repository = FakeAccountRepository()
    account = repository.seed_account(123, consent=CONSENT)
    assert account.id is not None
    repository.reservable["good"] = _preview()
    accounts = partial(InMemoryAccountService, repository)
    reservation = await accounts(actor=UserActor(discord_user_id=123)).reserve_minecraft_link("good")
    await accounts(actor=UserActor(discord_user_id=123)).release_minecraft_link("good", reservation.token)

    with pytest.raises(LinkReservationExpiredError):
        await accounts(actor=UserActor(discord_user_id=123, account_id=account.id)).link_minecraft_account(
            "good", consent=CONSENT, reservation_token=reservation.token
        )


async def test_consecutive_wrong_codes_lock_the_attempting_identity() -> None:
    repository = FakeAccountRepository()
    account = repository.seed_account(123, consent=CONSENT)
    assert account.id is not None
    accounts = partial(InMemoryAccountService, repository)

    for _ in range(VERIFICATION_MAX_CONSECUTIVE_FAILURES):
        with pytest.raises(InvalidVerificationCodeError):
            await accounts(actor=UserActor(discord_user_id=123, account_id=account.id)).link_minecraft_account(
                "bad", consent=CONSENT
            )

    # Lockout rejects even valid codes. Checking correctness first would still let guesses succeed.
    repository.link_result = _linked(account)
    with pytest.raises(VerificationAttemptsExhaustedError) as caught:
        await accounts(actor=UserActor(discord_user_id=123, account_id=account.id)).link_minecraft_account(
            "valid", consent=CONSENT
        )
    assert caught.value.retry_after > 0
    assert caught.value.public_context == {"retry_after": caught.value.retry_after}


async def test_alias_claim_needs_no_privacy_receipt() -> None:
    repository = FakeAccountRepository()
    seeded = repository.seed_account(123)
    assert seeded.id is not None
    repository.aliases[1] = CreatorAlias(id=1, name="OldName")

    claim = await InMemoryAccountService(repository, actor=UserActor(account_id=seeded.id)).request_alias_claim(
        "OldName"
    )
    assert claim.account_id == seeded.id


async def test_merge_requires_recent_proof_of_two_distinct_accounts() -> None:
    repository = FakeAccountRepository()
    repository.merge_result = AccountMerge(1, 2, UUID(int=1), UUID(int=2))
    accounts = partial(InMemoryAccountService, repository)

    result = await accounts(actor=UserActor(account_id=1)).merge_accounts(
        RecentAccountProof(1, NOW), RecentAccountProof(2, NOW), now=NOW
    )
    assert result == repository.merge_result

    with pytest.raises(InvalidMergeProofError):
        await accounts(actor=UserActor(account_id=1)).merge_accounts(
            RecentAccountProof(1, NOW), RecentAccountProof(1, NOW), now=NOW
        )
    with pytest.raises(InvalidMergeProofError):
        await accounts(actor=UserActor(account_id=1)).merge_accounts(
            RecentAccountProof(1, NOW.subtract(minutes=11)), RecentAccountProof(2, NOW), now=NOW
        )


async def test_deletion_requires_a_recent_sign_in_to_the_same_account() -> None:
    repository = FakeAccountRepository()
    accounts = partial(InMemoryAccountService, repository)
    context = ActingContext.direct(UserActor(account_id=1))

    for stale in (RecentAccountProof(2, NOW), RecentAccountProof(1, NOW.subtract(minutes=11))):
        with pytest.raises(RecentSignInRequiredError):
            await accounts(actor=context.effective).delete_account(stale, CreditRetention.REMOVE, now=NOW)
    assert repository.deletions == []

    await accounts(actor=context.effective).delete_account(RecentAccountProof(1, NOW), CreditRetention.REMOVE, now=NOW)
    assert repository.deletions == [(1, CreditRetention.REMOVE)]


async def test_refresh_looks_up_the_current_name_and_delegates() -> None:
    repository = FakeAccountRepository()
    account = repository.seed_account(1, consent=CONSENT, java_uuid=JAVA_UUID)
    assert account.id is not None

    refresh = await InMemoryAccountService(
        repository, username="RenamedPlayer", actor=UserActor(account_id=account.id)
    ).refresh_java_identity(account.id)

    assert repository.refreshed == (account.id, JAVA_UUID, "RenamedPlayer")
    assert refresh.renamed is True
    assert refresh.previous_name == "Player"
    assert refresh.current_name == "RenamedPlayer"


class TestProfiles:
    async def test_public_profile_applies_visibility(self) -> None:
        repository = FakeAccountRepository()
        account = repository.seed_account(1, consent=CONSENT)
        assert account.id is not None
        assert account.public_account_id is not None
        accounts = partial(InMemoryAccountService, repository)
        await repository.upsert_profile(account.id, ProfileUpdate(display_name="Notch", hidden=True))

        public = await accounts(actor=AnonymousActor()).get_public_profile(account.public_account_id)

        assert public is not None
        assert public.hidden
        assert public.display_name is None


class TestMergeCodes:
    """The two-sided proof: minting is the absorbed side, redeeming is the survivor."""

    async def test_a_minted_code_previews_and_completes(self) -> None:
        repository = FakeAccountRepository()
        survivor = repository.seed_account(1, consent=CONSENT)
        absorbed = repository.seed_account(2, consent=CONSENT)
        assert survivor.id is not None
        assert absorbed.id is not None
        repository.merge_result = AccountMerge(survivor.id, absorbed.id, UUID(int=1), UUID(int=2))
        accounts = partial(InMemoryAccountService, repository)

        code, ticket = await accounts(actor=UserActor(account_id=absorbed.id)).create_merge_code()
        preview = await accounts(actor=UserActor(account_id=survivor.id)).preview_merge(
            f"{code[:4]} {code[4:]}".lower()
        )

        assert ticket.account_id == absorbed.id
        assert preview.absorbed_public_account_id == absorbed.public_account_id
        assert preview.identity_count == 1

        merge = await accounts(actor=UserActor(account_id=survivor.id)).complete_merge(
            f"{code[:4]}-{code[4:]}", now=NOW
        )

        assert merge.surviving_account_id == survivor.id
        assert merge.absorbed_account_id == absorbed.id

    async def test_an_expired_ticket_is_refused(self) -> None:
        repository = FakeAccountRepository()
        survivor = repository.seed_account(1, consent=CONSENT)
        absorbed = repository.seed_account(2, consent=CONSENT)
        assert survivor.id is not None
        assert absorbed.id is not None
        accounts = partial(InMemoryAccountService, repository)
        code, _ = await accounts(actor=UserActor(account_id=absorbed.id)).create_merge_code()
        repository.expire_merge_tickets()

        with pytest.raises(InvalidMergeCodeError):
            await accounts(actor=UserActor(account_id=survivor.id)).complete_merge(code, now=NOW)


class TestMergeOffers:
    """A link conflict offers the identity holder's account to the linking account only."""

    async def test_an_offer_previews_and_completes_for_its_recipient_after_a_recent_sign_in(self) -> None:
        repository = FakeAccountRepository()
        survivor = repository.seed_account(1, consent=CONSENT)
        absorbed = repository.seed_account(2, consent=CONSENT)
        stranger = repository.seed_account(3, consent=CONSENT)
        repository.merge_result = AccountMerge(survivor.id, absorbed.id, UUID(int=1), UUID(int=2))
        await repository.offer_merge(
            surviving_account_id=survivor.id, absorbed_account_id=absorbed.id, ttl_seconds=MERGE_TICKET_TTL_SECONDS
        )
        accounts = partial(InMemoryAccountService, repository)
        context = ActingContext.direct(UserActor(account_id=survivor.id))
        offered = absorbed.public_account_id

        preview = await accounts(actor=context.effective).preview_merge_offer(offered)
        with pytest.raises(MergeOfferNotFoundError):
            await accounts(actor=UserActor(account_id=stranger.id)).preview_merge_offer(offered)
        with pytest.raises(RecentSignInRequiredError):
            await accounts(actor=context.effective).complete_merge_offer(
                offered, RecentAccountProof(survivor.id, NOW.subtract(hours=1)), now=NOW
            )
        merge = await accounts(actor=context.effective).complete_merge_offer(
            offered, RecentAccountProof(survivor.id, NOW), now=NOW
        )

        assert preview.absorbed_public_account_id == offered
        assert merge.absorbed_account_id == absorbed.id
        with pytest.raises(MergeOfferNotFoundError):
            await accounts(actor=context.effective).complete_merge_offer(
                offered, RecentAccountProof(survivor.id, NOW), now=NOW
            )
