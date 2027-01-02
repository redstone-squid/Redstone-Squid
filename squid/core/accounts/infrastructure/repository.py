"""SQLAlchemy account repository, keyed by account rather than by identity provider."""

import hashlib
import hmac
import secrets
import uuid
from collections.abc import Callable, Collection, Sequence
from itertools import batched

from sqlalchemy import ColumnElement, case, delete, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.accounts.application.ports import VerificationLinkResult
from squid.core.accounts.domain import (
    AccountMerge,
    CreditRetention,
    IdentityProvider,
    IdentityRefresh,
    LinkPreview,
    LinkReservation,
    PrivacyNoticeReceipt,
)
from squid.core.accounts.errors import (
    AccountIdentityNotFoundError,
    AccountNotFoundError,
    LastIdentityError,
    MinecraftAccountNotFoundError,
)
from squid.core.accounts.infrastructure.account_deletion import delete_account
from squid.core.accounts.infrastructure.account_merge import merge_accounts
from squid.core.accounts.models import (
    Account,
    AccountIdentity,
    CataloguePreference,
    MergeTicket,
    ProfileClearAudit,
)
from squid.core.accounts.models import VerificationAttempt as VerificationAttemptModel
from squid.core.accounts.models import VerificationCode as VerificationCodeModel
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import CreditKind
from squid.core.builds.models import Build, BuildCredit
from squid.core.creators.domain.handles import Handle
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.profiles import ProfileLink, ProfileUpdate
from squid.core.creators.infrastructure.attribution import creator_public_ids
from squid.core.creators.infrastructure.names import account_names
from squid.core.creators.infrastructure.repository import offer_linked_page
from squid.core.creators.models import Creator, CreatorHandle
from squid.core.edits.domain import Revision
from squid.core.edits.revisions import flush_revision
from squid.core.persistence.account_merge import AccountMergeContext
from squid.core.persistence.types import InstantUTC
from squid.core.sentinel import UNSET
from squid.core.settings.models import DiscordTitlePreference


def _hydrate_account(model: Account, identities: Sequence[AccountIdentity]) -> Account:
    """Populate identities and the consent receipt on the same loaded account."""
    model.identities = tuple(identities)
    model.consent = None
    if model.privacy_notice_version is not None and model.privacy_notice_acknowledged_at is not None:
        model.consent = PrivacyNoticeReceipt(
            version=model.privacy_notice_version, granted_at=model.privacy_notice_acknowledged_at
        )
    return model


class PostgresAccountRepository:
    """Store accounts, external identities, creator credits, and verification codes.

    Methods share the caller's transaction and do not commit. Callers must roll back
    after an error: for example, unlink_identity deletes before checking whether it
    removed the last identity, and relies on rollback when that check fails.
    """

    def __init__(self, active_session: Callable[[], AsyncSession], verification_code_pepper: str):
        self._active_session = active_session
        self._verification_code_pepper = verification_code_pepper

    # Account lookup and consent.

    async def account_exists(self, account_id: int) -> bool:
        return await self._active_session().scalar(select(Account.id).where(Account.id == account_id)) is not None

    async def verified_java_identity(self, *, account_id: int, java_uuid: uuid.UUID) -> AccountIdentity | None:
        """Return the account's verified identity for this Java UUID in one query."""
        return await self._active_session().scalar(
            select(AccountIdentity).where(
                AccountIdentity.account_id == account_id,
                AccountIdentity.provider == IdentityProvider.JAVA,
                AccountIdentity.subject == str(java_uuid),
                AccountIdentity.verified_at.is_not(None),
            )
        )

    async def create(
        self,
        *,
        consent: PrivacyNoticeReceipt | None = None,
        identities: Sequence[AccountIdentity] = (),
    ) -> Account:
        """Insert one account and its verified identities atomically."""
        session = self._active_session()
        account = Account(
            privacy_notice_version=None if consent is None else consent.version,
            privacy_notice_acknowledged_at=None if consent is None else consent.granted_at,
        )
        session.add(account)
        await session.flush()
        session.add(Creator.for_account(account))
        rows = [self._attach_identity(account.id, identity) for identity in identities]
        session.add_all(rows)
        await session.flush()
        for identity in rows:
            await self._adopt(session, account, identity)
        return _hydrate_account(account, sorted(rows, key=lambda row: (row.provider, row.id)))

    async def lock_for_edit(self, account_id: int) -> Account:
        session = self._active_session()
        account = await session.get(Account, account_id, with_for_update=True)
        if account is None:
            raise AccountNotFoundError(account_id)
        return await self._load_account(session, account)

    async def flush_edit_revision(self, account: Account, expected: Revision) -> Revision:
        return await flush_revision(self._active_session(), account, expected)

    async def get(self, account_id: int) -> Account | None:
        """Return an account by internal identifier."""
        session = self._active_session()
        account = await session.get(Account, account_id)
        return None if account is None else await self._load_account(session, account)

    async def map_by_id(self, account_ids: Sequence[int]) -> dict[int, Account]:
        """Return known accounts and their identities in at most two queries."""
        session = self._active_session()
        if not account_ids:
            return {}
        accounts = (
            await session.scalars(select(Account).where(Account.id.in_(set(account_ids))).order_by(Account.id))
        ).all()
        return await self._load_accounts(session, accounts)

    async def account_ids_for_discord_users(self, user_ids: Collection[int]) -> dict[int, int]:
        accounts: dict[int, int] = {}
        for batch in batched(user_ids, 5000, strict=False):
            rows = await self._active_session().execute(
                select(AccountIdentity.subject, AccountIdentity.account_id).where(
                    AccountIdentity.provider == IdentityProvider.DISCORD,
                    AccountIdentity.subject.in_([str(user_id) for user_id in batch]),
                )
            )
            accounts.update((int(subject), account_id) for subject, account_id in rows)
        return accounts

    async def account_id_for_identity(self, provider: IdentityProvider, subject: str) -> int | None:
        return await self._active_session().scalar(
            select(AccountIdentity.account_id).where(
                AccountIdentity.provider == provider, AccountIdentity.subject == subject
            )
        )

    async def get_by_identity(self, provider: IdentityProvider, subject: str) -> Account | None:
        """Return the account holding one canonical provider subject."""
        session = self._active_session()
        model = await session.scalar(
            select(Account)
            .join(AccountIdentity, AccountIdentity.account_id == Account.id)
            .where(AccountIdentity.provider == provider, AccountIdentity.subject == subject)
        )
        return None if model is None else await self._load_account(session, model)

    @classmethod
    async def _adopt(cls, session: AsyncSession, account: Account, identity: AccountIdentity) -> None:
        """Bring over what was stored under a newly linked ID."""
        await cls._adopt_title_preference(session, account, identity)
        await offer_linked_page(session, account.id, Platform(identity.provider), identity.subject)

    @staticmethod
    async def _adopt_title_preference(session: AsyncSession, account: Account, identity: AccountIdentity) -> None:
        if identity.discord_id is None:
            return
        value = await session.scalar(
            delete(DiscordTitlePreference)
            .where(DiscordTitlePreference.discord_id == identity.discord_id)
            .returning(DiscordTitlePreference.title_baseline)
        )
        if account.title_baseline is None:
            account.title_baseline = value

    async def link_browser_identity(self, account_id: int, provider: IdentityProvider, subject: str) -> bool:
        """Attach a verified identity unless another account owns it."""
        session = self._active_session()
        account = await self.lock_for_edit(account_id)
        identity = AccountIdentity.for_provider(provider, subject)
        inserted = await session.scalar(
            insert(AccountIdentity)
            .values(account_id=account_id, provider=provider, subject=identity.subject, verified_at=Instant.now())
            .on_conflict_do_nothing(index_elements=[AccountIdentity.provider, AccountIdentity.subject])
            .returning(AccountIdentity.id)
        )
        if inserted is not None:
            await self._adopt(session, account, identity)
            account.revision += 1
            return True
        holder = await self._find_account(session, provider, identity.subject)
        return holder is not None and holder.id == account_id

    async def get_or_create_identity(
        self, provider: IdentityProvider, subject: str, *, consent: PrivacyNoticeReceipt | None = None
    ) -> Account:
        """Resolve one external identity, atomically creating its account when absent.

        `consent` is written only on the row this call creates. An account that already exists is
        returned untouched, because a receipt is evidence that somebody was asked, and this method
        cannot tell whether the caller asked or merely arrived holding a subject.
        """
        identity = AccountIdentity.for_provider(provider, subject)
        session = self._active_session()
        existing = await self._find_account(session, identity.provider, identity.subject)
        if existing is not None:
            return await self._load_account(session, existing)

        candidate = Account(
            privacy_notice_version=None if consent is None else consent.version,
            privacy_notice_acknowledged_at=None if consent is None else consent.granted_at,
        )
        session.add(candidate)
        await session.flush()
        # Rides the same transaction as the candidate account: if the identity insert loses
        # the race below, deleting the candidate takes this row with it via CASCADE.
        session.add(Creator.for_account(candidate))
        inserted_id = await session.scalar(
            insert(AccountIdentity)
            .values(
                account_id=candidate.id,
                provider=identity.provider,
                subject=identity.subject,
                verified_at=Instant.now(),
            )
            .on_conflict_do_nothing(index_elements=[AccountIdentity.provider, AccountIdentity.subject])
            .returning(AccountIdentity.id)
        )
        if inserted_id is None:
            await session.delete(candidate)
            await session.flush()
            holder = await self._find_account(session, identity.provider, identity.subject)
            assert holder is not None
            return await self._load_account(session, holder)
        await self._adopt(session, candidate, identity)
        return await self._load_account(session, candidate)

    async def update_consent(self, account_id: int, consent: PrivacyNoticeReceipt) -> Account:
        """Replace an account's privacy-notice receipt."""
        session = self._active_session()
        model = await session.get(Account, account_id, with_for_update=True)
        if model is None:
            raise AccountNotFoundError(account_id)
        model.privacy_notice_version = consent.version
        model.privacy_notice_acknowledged_at = consent.granted_at
        await session.flush()
        return await self._load_account(session, model)

    # Linked identities and the profile fields that may refer to them.

    async def unlink_identity(self, account_id: int, identity_id: int) -> AccountIdentity | None:
        """Remove one owned identity, refusing to remove the account's last sign-in identity.

        Addressed by id because a merge can leave multiple identities from the same provider.
        Creator credit is independent of sign-in identities and remains untouched.
        """
        session = self._active_session()
        # Link and merge paths take this same lock, so concurrent unlinks see each other's
        # deletes before checking what remains.
        model = await session.get(Account, account_id, with_for_update=True)
        if model is None:
            return None
        account = await self._load_account(session, model)
        if not any(identity.id == identity_id for identity in account.identities):
            return None
        if not account.can_unlink(identity_id):
            raise LastIdentityError(account_id=account_id)
        removed = await session.scalar(
            delete(AccountIdentity).where(AccountIdentity.id == identity_id).returning(AccountIdentity)
        )
        account.revision += 1
        return removed

    async def set_identity_visibility(self, account_id: int, identity_id: int, *, is_public: bool) -> AccountIdentity:
        """Publish or withhold one identity on the account's public profile."""
        session = self._active_session()
        account = await self.lock_for_edit(account_id)
        updated = await session.scalar(
            update(AccountIdentity)
            .where(
                AccountIdentity.id == identity_id,
                AccountIdentity.account_id == account_id,
            )
            .values(is_public=is_public)
            .returning(AccountIdentity)
        )
        if updated is None:
            raise AccountIdentityNotFoundError(identity_id, account_id=account_id)
        account.revision += 1
        return updated

    async def record_username(self, provider: IdentityProvider, subject: str, username: str) -> None:
        """Save the username last seen for a linked identity."""
        await self._active_session().execute(
            update(AccountIdentity)
            .where(
                AccountIdentity.provider == provider,
                AccountIdentity.subject == subject,
                AccountIdentity.username.is_distinct_from(username),
            )
            .values(username=username)
        )

    async def record_avatar_key(self, provider: IdentityProvider, subject: str, avatar_key: str | None) -> None:
        """Save the avatar key last seen for a linked identity, or None when it has no avatar."""
        await self._active_session().execute(
            update(AccountIdentity)
            .where(
                AccountIdentity.provider == provider,
                AccountIdentity.subject == subject,
                AccountIdentity.avatar_key.is_distinct_from(avatar_key),
            )
            .values(avatar_key=avatar_key)
        )

    async def discord_ids_without_username(self) -> Sequence[int]:
        subjects = await self._active_session().scalars(
            select(AccountIdentity.subject)
            .where(AccountIdentity.provider == IdentityProvider.DISCORD, AccountIdentity.username.is_(None))
            .order_by(AccountIdentity.id)
        )
        return [int(subject) for subject in subjects]

    async def set_identity_avatar_key(self, account_id: int, identity_id: int, avatar_key: str | None) -> None:
        """Record the provider rendering key an avatar URL needs.

        Separate from the profile write because it is not a user edit: the bot refreshes it
        opportunistically whenever it happens to hold a fresh `discord.User`.
        """
        session = self._active_session()
        account = await self.lock_for_edit(account_id)
        changed = await session.scalar(
            update(AccountIdentity)
            .where(
                AccountIdentity.id == identity_id,
                AccountIdentity.account_id == account_id,
                AccountIdentity.avatar_key.is_distinct_from(avatar_key),
            )
            .values(avatar_key=avatar_key)
            .returning(AccountIdentity.id)
        )

        if changed is not None:
            account.revision += 1

    async def catalogue_preferences(self, account_id: int) -> Sequence[CataloguePreference]:
        rows = await self._active_session().scalars(
            select(CataloguePreference).where(CataloguePreference.account_id == account_id)
        )
        return rows.all()

    async def save_catalogue_preference(self, preference: CataloguePreference) -> None:
        if not preference.filters and not preference.sort:
            await self._active_session().execute(
                delete(CataloguePreference).where(
                    CataloguePreference.account_id == preference.account_id,
                    CataloguePreference.scope == preference.scope,
                )
            )
            return
        statement = insert(CataloguePreference).values(
            account_id=preference.account_id, scope=preference.scope, filters=preference.filters, sort=preference.sort
        )
        await self._active_session().execute(
            statement.on_conflict_do_update(
                index_elements=[CataloguePreference.account_id, CataloguePreference.scope],
                set_={"filters": statement.excluded.filters, "sort": statement.excluded.sort},
            )
        )

    async def get_profile(self, account_id: int) -> Creator | None:
        """Return an account's own page, visibility flags and all."""
        return await self._active_session().scalar(select(Creator).where(Creator.account_id == account_id))

    async def upsert_profile(self, account_id: int, update_request: ProfileUpdate) -> Creator:
        """Apply a validated partial edit to the account's own page."""
        session = self._active_session()
        # Match unlink and merge lock order so an avatar cannot disappear after its ownership check.
        account = await session.get(Account, account_id, with_for_update=True)
        if account is None:
            raise AccountNotFoundError(account_id)
        model = await session.scalar(select(Creator).where(Creator.account_id == account_id).with_for_update())
        if model is None:
            raise AccountNotFoundError(account_id)
        avatar_identity_id = update_request.avatar_identity_id
        # An `int` is the only case that needs checking: UNSET leaves the avatar alone and
        # `None` clears it, and neither can point at somebody else's identity.
        if isinstance(avatar_identity_id, int):
            # The foreign key cannot express "and it must be yours" without a composite key
            # that would break ON DELETE SET NULL, so ownership is checked here.
            owner = await session.scalar(
                select(AccountIdentity.account_id).where(AccountIdentity.id == avatar_identity_id)
            )
            if owner != account_id:
                raise AccountIdentityNotFoundError(avatar_identity_id, account_id=account_id)
        was_hidden = model.hidden
        update_request.apply(model)
        if update_request.links is not UNSET:
            await self._replace_links(session, model.id, update_request.links)
        model.updated_at = Instant.now()
        account.revision += 1
        await session.flush()
        if was_hidden != model.hidden:
            await session.execute(
                text("""SELECT public.upsert_search_projection_request('build', target.build_id::text, 'upsert')
                FROM (SELECT DISTINCT build_id FROM public.credit_creators() WHERE account_id = :account_id ORDER BY build_id) target"""),
                {"account_id": account_id},
            )
        return model

    @staticmethod
    async def _replace_links(session: AsyncSession, creator_id: int, links: Sequence[ProfileLink]) -> None:
        """Make the owner's links the only public web addresses on their page. Other handles stay as they are."""
        listed: dict[tuple[Platform, str], tuple[Handle, str]] = {}
        for link in links:
            handle = Handle.parse(link.url)
            listed.setdefault((handle.platform, handle.key), (handle, link.label))
        group = select(Creator.id).where(or_(Creator.id == creator_id, Creator.canonical_id == creator_id))
        for row in await session.scalars(select(CreatorHandle).where(CreatorHandle.creator_id.in_(group))):
            if row.handle.is_link and (row.is_public or (row.platform, row.key) in listed):
                await session.delete(row)
        await session.flush()
        session.add_all(
            CreatorHandle.from_handle(creator_id, handle, is_public=True, label=label, position=position)
            for position, (handle, label) in enumerate(listed.values())
        )
        await session.flush()

    async def record_profile_clear(
        self, account_id: int, actor_account_id: int, operation_id: uuid.UUID, revision: int
    ) -> None:
        self._active_session().add(
            ProfileClearAudit(
                operation_id=operation_id,
                account_id=account_id,
                actor_account_id=actor_account_id,
                revision=revision,
            )
        )

    async def clear_profile(self, account_id: int) -> Creator:
        """Clear profile content and avatar selection, resetting hidden to False."""
        return await self.upsert_profile(
            account_id,
            ProfileUpdate(display_name=None, bio=None, pronouns=None, links=(), hidden=False, avatar_identity_id=None),
        )

    # Merge tickets authorize moving one existing account into another.

    async def replace_merge_ticket(self, account_id: int, code: str, ttl_seconds: int) -> MergeTicket:
        """Replace the account's merge ticket so only the newest code remains usable."""
        timestamp = Instant.now()
        expires_at = timestamp.add(seconds=ttl_seconds)
        digest = self.hash_verification_code(code)
        session = self._active_session()
        account = await session.get(Account, account_id)
        if account is None:
            raise AccountNotFoundError(account_id)
        await session.execute(
            insert(MergeTicket)
            .values(account_id=account_id, code_digest=digest, created_at=timestamp, expires_at=expires_at)
            .on_conflict_do_update(
                index_elements=[MergeTicket.account_id],
                set_={
                    "code_digest": digest,
                    "offered_to_account_id": None,
                    "created_at": timestamp,
                    "expires_at": expires_at,
                },
            )
        )
        return MergeTicket(account_id=account_id, created_at=timestamp, expires_at=expires_at)

    async def offer_merge(
        self, *, surviving_account_id: int, absorbed_account_id: int, ttl_seconds: int
    ) -> MergeTicket:
        """Replace the absorbed account's merge ticket with one only the surviving account may redeem."""
        timestamp = Instant.now()
        expires_at = timestamp.add(seconds=ttl_seconds)
        values = {
            "code_digest": "",
            "offered_to_account_id": surviving_account_id,
            "created_at": timestamp,
            "expires_at": expires_at,
        }
        await self._active_session().execute(
            insert(MergeTicket)
            .values(account_id=absorbed_account_id, **values)
            .on_conflict_do_update(index_elements=[MergeTicket.account_id], set_=values)
        )
        return MergeTicket(
            account_id=absorbed_account_id,
            offered_to_account_id=surviving_account_id,
            created_at=timestamp,
            expires_at=expires_at,
        )

    async def peek_merge_ticket(self, code: str) -> MergeTicket | None:
        """Return a live code ticket without spending it, for a confirmation screen."""
        return await self._active_session().scalar(select(MergeTicket).where(*self._live_code_ticket(code)))

    async def consume_merge_ticket(self, code: str) -> MergeTicket | None:
        """Delete and return a live code ticket, or return None if none matches.

        The caller must commit to consume the ticket. Rolling back restores it.
        """
        return await self._active_session().scalar(
            delete(MergeTicket).where(*self._live_code_ticket(code)).returning(MergeTicket)
        )

    async def peek_merge_offer(self, *, surviving_account_id: int, absorbed_account_id: int) -> MergeTicket | None:
        """Return the live ticket the absorbed account offers to the surviving one, without spending it."""
        return await self._active_session().scalar(
            select(MergeTicket).where(
                *self._live_offer(surviving_account_id=surviving_account_id, absorbed_account_id=absorbed_account_id)
            )
        )

    async def consume_merge_offer(self, *, surviving_account_id: int, absorbed_account_id: int) -> MergeTicket | None:
        """Delete and return the live offer between two accounts; the caller must commit."""
        return await self._active_session().scalar(
            delete(MergeTicket)
            .where(
                *self._live_offer(surviving_account_id=surviving_account_id, absorbed_account_id=absorbed_account_id)
            )
            .returning(MergeTicket)
        )

    def _live_code_ticket(self, code: str) -> tuple[ColumnElement[bool], ...]:
        return (
            MergeTicket.code_digest == self.hash_verification_code(code),
            MergeTicket.offered_to_account_id.is_(None),
            MergeTicket.expires_at > Instant.now(),
        )

    @staticmethod
    def _live_offer(*, surviving_account_id: int, absorbed_account_id: int) -> tuple[ColumnElement[bool], ...]:
        return (
            MergeTicket.account_id == absorbed_account_id,
            MergeTicket.offered_to_account_id == surviving_account_id,
            MergeTicket.expires_at > Instant.now(),
        )

    async def merge(self, *, surviving_account_id: int, absorbed_account_id: int) -> AccountMerge:
        """Move resources to one account and preserve the absorbed public ID as a redirect."""
        session = self._active_session()
        return await merge_accounts(
            session, AccountMergeContext(survivor=surviving_account_id, absorbed=absorbed_account_id)
        )

    async def delete(self, account_id: int, credits: CreditRetention) -> None:
        """Erase the account and leave its row as a tombstone; see `delete_account`."""
        await delete_account(self._active_session(), account_id, credits, pepper=self._verification_code_pepper)

    # Public IDs and names.

    async def account_id_for_public_id(self, public_id: uuid.UUID) -> int | None:
        """Return the account a public ID names, following merge redirects."""
        return (await self.account_ids_for_public_ids((public_id,))).get(public_id)

    async def account_ids_for_public_ids(self, public_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, int]:
        if not public_ids:
            return {}
        ids = creator_public_ids()
        rows = await self._active_session().execute(
            select(ids.c.public_id, Creator.account_id)
            .join(Creator, Creator.id == ids.c.creator_id)
            .where(ids.c.public_id.in_(public_ids))
        )
        return {public_id: account_id for public_id, account_id in rows if account_id is not None}

    async def public_ids_for(self, account_ids: Collection[int]) -> dict[int, uuid.UUID]:
        if not account_ids:
            return {}
        rows = await self._active_session().execute(
            select(Account.id, Account.public_account_id).where(Account.id.in_(account_ids))
        )
        return {account_id: public_id for account_id, public_id in rows}

    async def staff_names_for(self, account_ids: Collection[int]) -> dict[int, str]:
        return await account_names(self._active_session(), account_ids, private=True)

    # Verification-code reservations, attempt limits, and Java identity linking.

    def hash_verification_code(self, code: str) -> str:
        """Return a hex HMAC-SHA256 digest using the deployment pepper.

        Used for verification codes, merge codes, and reservation tokens. Human-entered
        codes need expiry and attempt limits in addition to hashing; see
        `docs/credential-hashing.md`.
        """
        # codeql[py/weak-sensitive-data-hashing]
        return hmac.digest(self._verification_code_pepper.encode(), code.encode(), hashlib.sha256).hex()

    def _reservation_holds(self, row: VerificationCodeModel, token: str) -> bool:
        """Whether *token* is the live hold on *row*."""
        if row.reserved_token is None or row.reserved_until is None:
            return False
        return hmac.compare_digest(row.reserved_token, self.hash_verification_code(token)) and (
            row.reserved_until > Instant.now()
        )

    async def reserve_verification_code(self, code: str, *, ttl_seconds: int) -> LinkReservation | None:
        """Hold a valid code and return its token, deadline, and current link preview.

        Return None for an unknown, expired, spent, or already reserved code. The hold
        stores no caller identity and does not extend the code's own expiry, which is
        checked again at redemption.
        """
        timestamp = Instant.now()
        session = self._active_session()
        row = await session.scalar(
            select(VerificationCodeModel)
            .where(
                VerificationCodeModel.expires > timestamp,
                VerificationCodeModel.code == self.hash_verification_code(code),
                VerificationCodeModel.valid.is_(True),
                or_(
                    VerificationCodeModel.reserved_until.is_(None),
                    VerificationCodeModel.reserved_until <= timestamp,
                ),
            )
            .with_for_update()
        )
        if row is None:
            return None

        token = secrets.token_urlsafe(32)
        expires_at = timestamp.add(seconds=ttl_seconds)
        row.reserved_token = self.hash_verification_code(token)
        row.reserved_until = expires_at
        preview = await self._preview_link(session, row)
        return LinkReservation(token=token, expires_at=expires_at, preview=preview)

    async def _preview_link(self, session: AsyncSession, row: VerificationCodeModel) -> LinkPreview:
        """Describe the effects of redeeming *row* without redeeming it."""
        java_subject = str(row.minecraft_uuid)
        held_elsewhere = await session.scalar(
            select(AccountIdentity.id).where(
                AccountIdentity.provider == IdentityProvider.JAVA,
                AccountIdentity.subject == java_subject,
            )
        )
        credited_builds = await session.scalar(
            select(func.count(func.distinct(BuildCredit.build_id)))
            .join(Build, Build.id == BuildCredit.build_id)
            .where(
                BuildCredit.kind == CreditKind.JAVA,
                BuildCredit.subject == java_subject,
                BuildCredit.creator_id.is_(None),
                BuildCredit.creator_source == "automatic",
                Build.submission_status == BuildStatus.APPROVED,
            )
        )
        return LinkPreview(
            java_uuid=row.minecraft_uuid,
            username=row.username,
            credited_builds=credited_builds or 0,
            java_uuid_held_elsewhere=held_elsewhere is not None,
        )

    async def release_verification_code(self, code: str, reservation_token: str) -> bool:
        """Drop a hold so the code is usable again at once rather than after the deadline.

        Idempotent, and safe to call for a hold that already lapsed or was taken over, because it
        only clears a row whose live token matches.
        """
        session = self._active_session()
        row = await session.scalar(
            select(VerificationCodeModel)
            .where(VerificationCodeModel.code == self.hash_verification_code(code))
            .with_for_update()
        )
        if row is None or not self._reservation_holds(row, reservation_token):
            return False
        row.reserved_token = None
        row.reserved_until = None
        return True

    async def verification_lockout(self, provider: IdentityProvider, subject: str) -> Instant | None:
        """Return when an identity's redemption lockout ends, or `None` when it may try."""
        session = self._active_session()
        locked_until = await session.scalar(
            select(VerificationAttemptModel.locked_until).where(
                VerificationAttemptModel.provider == provider,
                VerificationAttemptModel.subject == subject,
            )
        )
        return locked_until if locked_until is not None and locked_until > Instant.now() else None

    async def record_verification_failure(
        self, provider: IdentityProvider, subject: str, *, max_failures: int, lockout_seconds: int
    ) -> Instant | None:
        """Count one refused code and return the lockout instant when this failure caused one.

        The increment is a single upsert rather than a read-modify-write, so concurrent guesses
        cannot each read the same count and overwrite one another — which would have made the cap
        trivially evadable by sending attempts in parallel.
        """
        timestamp = Instant.now()
        locked_until = timestamp.add(seconds=lockout_seconds)
        # Reaching the cap resets the count as it starts the cooling-off period, so the window after
        # a lockout is a fresh budget rather than an instant re-lock on the next single failure.
        reached_cap = VerificationAttemptModel.consecutive_failures + 1 >= max_failures
        first_failure_caps = max_failures <= 1
        # Typed explicitly: inside `case()` the bind is not associated with the column, so it loses
        # the `InstantUTC` adapter and reaches asyncpg as a bare `Instant` it cannot encode.
        lockout_bind = literal(locked_until, InstantUTC())
        statement = (
            insert(VerificationAttemptModel)
            .values(
                provider=provider,
                subject=subject,
                consecutive_failures=0 if first_failure_caps else 1,
                locked_until=lockout_bind if first_failure_caps else None,
                updated_at=timestamp,
            )
            .on_conflict_do_update(
                index_elements=[VerificationAttemptModel.provider, VerificationAttemptModel.subject],
                set_={
                    "consecutive_failures": case(
                        (reached_cap, 0), else_=VerificationAttemptModel.consecutive_failures + 1
                    ),
                    "locked_until": case((reached_cap, lockout_bind), else_=VerificationAttemptModel.locked_until),
                    "updated_at": timestamp,
                },
            )
            .returning(VerificationAttemptModel.locked_until, VerificationAttemptModel.consecutive_failures)
        )
        session = self._active_session()
        stored_lockout, failures = (await session.execute(statement)).one()
        # Only the attempt that reaches the cap resets the counter to zero.
        return stored_lockout if failures == 0 else None

    async def clear_verification_failures(self, provider: IdentityProvider, subject: str) -> None:
        """Forget an identity's failures after a successful redemption."""
        session = self._active_session()
        await session.execute(
            delete(VerificationAttemptModel).where(
                VerificationAttemptModel.provider == provider,
                VerificationAttemptModel.subject == subject,
            )
        )

    async def consume_code_and_link_account(
        self,
        *,
        account_id: int,
        code: str,
        consent: PrivacyNoticeReceipt,
        reservation_token: str | None = None,
    ) -> VerificationLinkResult:
        """Consume a code and link its Java identity within the caller's transaction.

        The account must already exist. A supplied reservation_token must still match
        the live hold. Identity conflicts leave the code unconsumed. A successful link
        records consent. Credits naming the player's UUID then belong to the account,
        unless staff gave them to someone else.
        """
        session = self._active_session()
        verification_code = await session.scalar(
            select(VerificationCodeModel)
            .where(
                VerificationCodeModel.expires > Instant.now(),
                VerificationCodeModel.code == self.hash_verification_code(code),
                VerificationCodeModel.valid.is_(True),
            )
            .with_for_update()
        )
        if verification_code is None:
            return VerificationLinkResult()
        if reservation_token is not None and not self._reservation_holds(verification_code, reservation_token):
            return VerificationLinkResult(reservation_expired=True)

        account = await session.get(Account, account_id, with_for_update=True)
        if account is None:
            raise AccountNotFoundError(account_id)
        # Check both directions before consuming the code: the account's link and the UUID's owner.
        java_subject = str(verification_code.minecraft_uuid)
        java_holder = await self._find_account(session, IdentityProvider.JAVA, java_subject, for_update=True)
        existing_java = await session.scalar(
            select(AccountIdentity).where(
                AccountIdentity.account_id == account.id,
                AccountIdentity.provider == IdentityProvider.JAVA,
            )
        )
        if existing_java is not None and existing_java.subject != java_subject:
            return VerificationLinkResult(
                account=await self._load_account(session, account),
                conflicting_java_uuid=uuid.UUID(existing_java.subject),
            )
        if java_holder is not None and java_holder.id != account.id:
            return VerificationLinkResult(
                account=await self._load_account(session, account),
                conflicting_java_uuid=verification_code.minecraft_uuid,
            )

        # Save the verified identity and consent receipt.
        previous_name = None
        if existing_java is None:
            identity = self._attach_identity(
                account.id,
                AccountIdentity.java(
                    verification_code.minecraft_uuid,
                    username=verification_code.username,
                    verified_at=Instant.now(),
                ),
            )
            session.add(identity)
            await session.flush()
            await self._adopt(session, account, identity)
        else:
            previous_name = existing_java.display_name
            existing_java.display_name = verification_code.username
            existing_java.verified_at = Instant.now()
        account.revision += 1
        account.privacy_notice_version = consent.version
        account.privacy_notice_acknowledged_at = consent.granted_at
        verification_code.valid = False

        refresh = IdentityRefresh(
            account_id=account.id,
            java_uuid=verification_code.minecraft_uuid,
            current_name=verification_code.username,
            previous_name=previous_name,
        )
        await session.flush()
        return VerificationLinkResult(
            account=await self._load_account(session, account),
            refresh=refresh,
        )

    async def refresh_java_identity(
        self,
        *,
        account_id: int,
        java_uuid: uuid.UUID,
        username: str,
    ) -> IdentityRefresh:
        """Record a freshly observed Java name. Credits keep the names their builds were published with."""
        session = self._active_session()
        account = await session.get(Account, account_id, with_for_update=True)
        if account is None:
            raise AccountNotFoundError(account_id)
        identity = await session.scalar(
            select(AccountIdentity)
            .where(
                AccountIdentity.account_id == account_id,
                AccountIdentity.provider == IdentityProvider.JAVA,
                AccountIdentity.subject == str(java_uuid),
            )
            .with_for_update()
        )
        if identity is None:
            raise MinecraftAccountNotFoundError(java_uuid)
        previous_name = identity.display_name
        identity.display_name = username
        identity.verified_at = Instant.now()
        account.revision += 1
        return IdentityRefresh(
            account_id=account.id, java_uuid=java_uuid, current_name=username, previous_name=previous_name
        )

    async def replace_verification_code(
        self,
        *,
        minecraft_uuid: uuid.UUID,
        code: str,
        username: str,
    ) -> bool:
        """Replace the UUID's codes with a new one, keeping one row per UUID.

        Returns:
            False, with nothing inserted, when another UUID already holds a valid row with this code.
            Lookups match on the code alone, so a duplicate would be ambiguous.
        """
        session = self._active_session()
        await session.execute(
            delete(VerificationCodeModel).where(VerificationCodeModel.minecraft_uuid == minecraft_uuid)
        )
        inserted = await session.execute(
            insert(VerificationCodeModel)
            .values(minecraft_uuid=minecraft_uuid, code=self.hash_verification_code(code), username=username)
            .on_conflict_do_nothing(index_elements=["code"], index_where=text("valid"))
            .returning(VerificationCodeModel.id)
        )
        return inserted.scalar_one_or_none() is not None

    @staticmethod
    def _attach_identity(account_id: int, identity: AccountIdentity) -> AccountIdentity:
        identity.account_id = account_id
        identity.verified_at = identity.verified_at or Instant.now()
        return identity

    @staticmethod
    async def _find_account(
        session: AsyncSession,
        provider: IdentityProvider,
        subject: str,
        *,
        for_update: bool = False,
    ) -> Account | None:
        statement = (
            select(Account)
            .join(AccountIdentity, AccountIdentity.account_id == Account.id)
            .where(AccountIdentity.provider == provider, AccountIdentity.subject == subject)
        )
        if for_update:
            statement = statement.with_for_update(of=Account)
        return await session.scalar(statement)

    @classmethod
    async def _load_account(cls, session: AsyncSession, account: Account) -> Account:
        loaded = await cls._load_accounts(session, [account])
        return loaded[account.id]

    @staticmethod
    async def _load_accounts(session: AsyncSession, accounts: Sequence[Account]) -> dict[int, Account]:
        """Load identities for several accounts in one query.

        Fetch all identities together so loading a list of accounts takes two queries.
        """
        if not accounts:
            return {}
        account_ids = [account.id for account in accounts]
        identities = (
            await session.scalars(
                select(AccountIdentity)
                .where(AccountIdentity.account_id.in_(account_ids))
                .order_by(AccountIdentity.provider, AccountIdentity.id)
            )
        ).all()
        grouped: dict[int, list[AccountIdentity]] = {account_id: [] for account_id in account_ids}
        for identity in identities:
            grouped[identity.account_id].append(identity)
        return {account.id: _hydrate_account(account, grouped[account.id]) for account in accounts}
