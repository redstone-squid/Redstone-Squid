"""Store public creators and the names that builds credit."""

import uuid
from typing import TYPE_CHECKING, override

from sqlalchemy import (
    UUID,
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.engine.default import DefaultExecutionContext
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm.attributes import get_history
from sqlalchemy.types import TypeDecorator

from squid.core.creators.domain.names import fold_creator_name
from squid.core.creators.domain.profiles import ProfileLink
from squid.core.persistence.base import Base
from squid.core.persistence.mixins import AuditTimestampsMixin, CreatedAtMixin


def _fold_from_name(context: DefaultExecutionContext) -> str:
    """Derive the normalized alias for ORM and Core inserts."""
    return fold_creator_name(context.get_current_parameters()["name"])


class ProfileLinks(TypeDecorator[tuple[ProfileLink, ...]]):
    """Store profile links as the existing JSON array."""

    impl = JSONB
    cache_ok = True

    @override
    def process_bind_param(
        self, value: tuple[ProfileLink, ...] | None, dialect: Dialect
    ) -> list[dict[str, str]] | None:
        return None if value is None else [{"label": link.label, "url": link.url} for link in value]

    @override
    def process_result_value(
        self, value: list[dict[str, str]] | None, dialect: Dialect
    ) -> tuple[ProfileLink, ...] | None:
        return None if value is None else tuple(ProfileLink(**link) for link in value)


class Creator(AuditTimestampsMixin, Base, kw_only=True):
    """A public person: their page and what it shows.

    Every account has one until it is deleted, with the account's own public ID. A creator without an account was merged
    into another, and keeps its row so that old links lead to the survivor.
    """

    __tablename__ = "creators"
    __table_args__ = (
        UniqueConstraint("public_id", name="creators_public_id_key"),
        UniqueConstraint("account_id", name="creators_account_id_key"),
        # An account's public ID is also its creator's, so either one links to the page.
        ForeignKeyConstraint(
            ["account_id", "public_id"],
            ["accounts.id", "accounts.public_account_id"],
            name="creators_account_fkey",
            ondelete="CASCADE",
        ),
        CheckConstraint("merged_into_id <> id", name="creators_not_merged_into_itself"),
        CheckConstraint("account_id IS NULL OR merged_into_id IS NULL", name="creators_merged_has_no_account"),
        # Length and shape only. The application owns normalization (NFKC-fold, trim, control
        # character rejection) for the same reason `credited_names.normalized_name` does, so
        # these catch a hand-written SQL insert rather than defining the value.
        CheckConstraint(
            "display_name IS NULL OR char_length(display_name) BETWEEN 1 AND 64", name="creators_display_name_length"
        ),
        CheckConstraint(
            "display_name IS NULL OR display_name = btrim(display_name)", name="creators_display_name_trimmed"
        ),
        CheckConstraint("bio IS NULL OR char_length(bio) BETWEEN 1 AND 500", name="creators_bio_length"),
        CheckConstraint("pronouns IS NULL OR char_length(pronouns) BETWEEN 1 AND 40", name="creators_pronouns_length"),
        CheckConstraint(
            "jsonb_typeof(links) = 'array' AND jsonb_array_length(links) <= 10", name="creators_links_shape"
        ),
        # Index the foreign keys so deleting an identity or a creator does not scan every creator.
        Index("creators_avatar_identity_idx", "avatar_identity_id"),
        Index("creators_merged_into_idx", "merged_into_id"),
    )
    # Starts far above account IDs, so using one in place of the other finds nobody rather than someone else.
    id: Mapped[int] = mapped_column(Integer, Identity(start=1_000_001), primary_key=True, default=None)
    public_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()"), default_factory=uuid.uuid4
    )
    account_id: Mapped[int | None] = mapped_column(Integer, default=None)
    merged_into_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("creators.id", name="creators_merged_into_id_fkey", ondelete="CASCADE"), default=None
    )
    """The creator this one was merged into, which is never itself merged."""

    display_name: Mapped[str | None] = mapped_column(Text, default=None)
    """Public display name, independent of the names printed on builds."""

    bio: Mapped[str | None] = mapped_column(Text, default=None)
    pronouns: Mapped[str | None] = mapped_column(Text, default=None)
    links: Mapped[tuple[ProfileLink, ...]] = mapped_column(
        ProfileLinks(), nullable=False, server_default=text("'[]'::jsonb"), default_factory=tuple
    )
    """Published links, stored as a JSON array. Replace the tuple when editing links."""

    hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    """Whether to hide the page. Names printed on builds stay, without leading to the creator."""

    avatar_identity_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("account_identities.id", name="creators_avatar_identity_id_fkey", ondelete="SET NULL"),
        default=None,
    )
    """Linked identity used for the avatar. Unlinking it clears this choice; writes check account ownership."""

    @classmethod
    def for_account(cls, account: Account) -> Creator:
        """An empty, visible creator for a saved account."""
        return cls(account_id=account.id, public_id=account.public_account_id)


class CreditedNameEntry(CreatedAtMixin, Base, kw_only=True):
    """A searchable spelling shared by build credits. Ownership is recorded on each credit."""

    __tablename__ = "credited_names"
    __table_args__ = (
        UniqueConstraint("normalized_name", name="credited_names_normalized_name_key"),
        Index(
            # The unique constraint above serves equality only; a creator typeahead needs a prefix
            # scan, which under a non-C collation requires an explicit `text_pattern_ops` index.
            "credited_names_normalized_name_prefix_idx",
            "normalized_name",
            postgresql_ops={"normalized_name": "text_pattern_ops"},
        ),
        CheckConstraint(
            # The application owns the folding (`fold_creator_name`), which Postgres cannot
            # reproduce. These checks catch surrounding spaces and ASCII capitals in
            # raw SQL writes, but do not prove that the full Unicode fold was applied.
            "normalized_name = btrim(normalized_name) AND normalized_name !~ '[A-Z]'",
            name="credited_names_normalized_name_folded",
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True, default=None)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_name: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        insert_default=_fold_from_name,
        init=False,
    )


@event.listens_for(CreditedNameEntry, "before_update")
def _refold_on_name_change(_mapper: object, _connection: object, target: CreditedNameEntry) -> None:
    """Recompute the normalized alias when its display spelling changes."""
    if get_history(target, "name").has_changes():
        target.normalized_name = fold_creator_name(target.name)


if TYPE_CHECKING:
    from squid.core.accounts.models import Account
