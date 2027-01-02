"""Store public creators and the names that builds credit."""

import uuid
from typing import TYPE_CHECKING, Literal, TypedDict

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
    SmallInteger,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine.default import DefaultExecutionContext
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm.attributes import get_history
from whenever import Instant

from squid.core.creators.domain.handles import Handle, HandleJSON
from squid.core.creators.domain.names import fold_creator_name
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.suggestions import SuggestionStatus
from squid.core.persistence.base import Base
from squid.core.persistence.mixins import AuditTimestampsMixin, CreatedAtMixin
from squid.core.persistence.types import InstantUTC, StrEnumText

_PLATFORM_VALUES = ", ".join(f"'{platform.value}'" for platform in Platform)


def _fold_from_name(context: DefaultExecutionContext) -> str:
    """Derive the normalized alias for ORM and Core inserts."""
    return fold_creator_name(context.get_current_parameters()["name"])


class Creator(AuditTimestampsMixin, Base, kw_only=True):
    """A public person: their page and what it shows.

    Every account has one until it is deleted, with the account's own public ID. Anyone else is unclaimed:
    members suggest changes to the page and staff settle them. A merged creator keeps its row, handles and
    credits, which all resolve to `canonical_id`.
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
        CheckConstraint("(merged_into_id IS NULL) = (canonical_id IS NULL)", name="creators_merged_has_canonical"),
        CheckConstraint("account_id IS NULL OR NOT provisional", name="creators_account_is_not_provisional"),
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
        # Index the foreign keys so deleting an identity or a creator does not scan every creator.
        Index("creators_avatar_identity_idx", "avatar_identity_id"),
        Index("creators_merged_into_idx", "merged_into_id"),
        Index("creators_canonical_idx", "canonical_id"),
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
    """The creator this one was merged into, which may be merged too. Clearing it undoes the merge."""
    canonical_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("creators.id", name="creators_canonical_id_fkey", ondelete="CASCADE"), default=None
    )
    """The end of the chain of merges, or null when this creator is not merged."""

    provisional: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    """Proposed by a suggestion nobody has approved yet, so only staff may see it."""

    display_name: Mapped[str | None] = mapped_column(Text, default=None)
    """Public display name, independent of the names printed on builds."""

    bio: Mapped[str | None] = mapped_column(Text, default=None)
    pronouns: Mapped[str | None] = mapped_column(Text, default=None)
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


class CreatorHandle(CreatedAtMixin, Base, kw_only=True):
    """Where a creator can be found elsewhere, as far as anyone has said.

    A linked `AccountIdentity` is already a verified handle and has no row here, so nothing can disagree
    with it. Linking one removes the row it confirms.
    """

    __tablename__ = "creator_handles"
    __table_args__ = (
        # One Discord user cannot belong to two creators.
        UniqueConstraint("platform", "stable_id", name="creator_handles_platform_stable_id_key"),
        UniqueConstraint("creator_id", "platform", "key", name="creator_handles_creator_key"),
        Index("creator_handles_key_idx", "platform", "key"),
        CheckConstraint(f"platform IN ({_PLATFORM_VALUES})", name="creator_handles_platform_check"),
        CheckConstraint("char_length(value) BETWEEN 1 AND 2048", name="creator_handles_value_length"),
        CheckConstraint("label IS NULL OR char_length(label) BETWEEN 1 AND 32", name="creator_handles_label_length"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    creator_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("creators.id", name="creator_handles_creator_id_fkey", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[Platform] = mapped_column(StrEnumText(Platform), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    stable_id: Mapped[str | None] = mapped_column(Text, default=None)
    """The platform's permanent ID. Credits naming it belong to this creator."""
    key: Mapped[str] = mapped_column(Text, nullable=False)
    """What two spellings of the same handle share (`Handle.key`)."""
    label: Mapped[str | None] = mapped_column(Text, default=None)
    """The name the owner gave a link."""
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    """Whether anyone may see it. Staff-only handles attribute no credits publicly."""
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"), default=0)

    @property
    def handle(self) -> Handle:
        return Handle(self.platform, self.value, self.stable_id)

    @property
    def username(self) -> str | None:
        """The value without decoration, when it is a name rather than an ID or an address."""
        if self.platform is Platform.WEBSITE or (self.stable_id is not None and self.stable_id in self.value):
            return None
        return self.value.rpartition("/")[2].removeprefix("@")

    @classmethod
    def from_handle(
        cls, creator_id: int, handle: Handle, *, is_public: bool, label: str | None = None, position: int = 0
    ) -> CreatorHandle:
        return cls(
            creator_id=creator_id,
            platform=handle.platform,
            value=handle.value,
            stable_id=handle.stable_id,
            key=handle.key,
            label=label,
            is_public=is_public,
            position=position,
        )


class RemovedHandle(CreatedAtMixin, Base, kw_only=True):
    """A handle its owner asked us to remove, kept only as a keyed digest so nobody can suggest it again."""

    __tablename__ = "removed_creator_handles"
    digest: Mapped[str] = mapped_column(Text, primary_key=True)


class SelectedCredit(TypedDict):
    build_id: int
    name: str
    creator_id: int | None


class SuggestedHandle(HandleJSON):
    decision: Literal["public", "staff", "rejected"] | None


class DroppedHandle(HandleJSON):
    id: int


class CreatorSuggestion(CreatedAtMixin, Base, kw_only=True):
    """A change to a creator: who asked for it, why, and what staff decided.

    Staff edits are filed already approved, so a creator's approved suggestions are its history. One
    suggestion can change several things: staff decide each handle and credit separately.
    """

    __tablename__ = "creator_suggestions"
    __table_args__ = (
        Index("creator_suggestions_creator_idx", "creator_id"),
        Index("creator_suggestions_merge_creator_idx", "merge_creator_id"),
        Index("creator_suggestions_suggested_by_idx", "suggested_by_account_id"),
        Index("creator_suggestions_resolved_by_idx", "resolved_by_account_id"),
        Index("creator_suggestions_undone_by_idx", "undone_by_account_id"),
        Index("creator_suggestions_build_idx", "build_id"),
        Index("creator_suggestions_pending_idx", "created_at", "id", postgresql_where=text("status = 'pending'")),
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="creator_suggestions_status_check"),
        CheckConstraint("(status = 'pending') = (resolved_at IS NULL)", name="creator_suggestions_resolved"),
        CheckConstraint("merge_creator_id <> creator_id", name="creator_suggestions_merges_another"),
        CheckConstraint("char_length(source) <= 1000", name="creator_suggestions_source_length"),
    )
    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True, init=False)
    creator_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("creators.id", name="creator_suggestions_creator_id_fkey", ondelete="SET NULL"),
        default=None,
    )
    """The creator to change. Null once a rejected new creator, or a deleted account's, is gone."""
    display_name: Mapped[str | None] = mapped_column(Text, default=None)
    """A new creator's name, or a better one for an existing creator."""
    handles: Mapped[list[SuggestedHandle]] = mapped_column(
        JSONB, default_factory=list, server_default=text("'[]'::jsonb")
    )
    removed_handles: Mapped[list[DroppedHandle]] = mapped_column(
        JSONB, default_factory=list, server_default=text("'[]'::jsonb")
    )
    selected_credits: Mapped[dict[str, SelectedCredit]] = mapped_column(
        JSONB, default_factory=dict, server_default=text("'{}'::jsonb")
    )
    """Credits to give the creator, by ID, with the owner each had when this was filed."""
    approved_credit_ids: Mapped[list[str]] = mapped_column(
        JSONB, default_factory=list, server_default=text("'[]'::jsonb")
    )
    merge_creator_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("creators.id", name="creator_suggestions_merge_creator_id_fkey", ondelete="SET NULL"),
        default=None,
    )
    """Another page about the same person, to merge into `creator_id`."""
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="", default="")
    """Where the suggester learned this: a link or a short explanation."""
    build_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("builds.id", name="creator_suggestions_build_id_fkey", ondelete="SET NULL"), default=None
    )
    """The build whose submission came with this suggestion."""
    suggested_by_account_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="creator_suggestions_suggested_by_fkey", ondelete="SET NULL"),
        default=None,
    )
    owner_agreed_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    """When the owner of the claimed page in a merge said both pages are theirs."""
    from_link: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    """The account linked an ID the other page already had, so its owner settles this without review."""
    status: Mapped[SuggestionStatus] = mapped_column(
        StrEnumText(SuggestionStatus), nullable=False, default=SuggestionStatus.PENDING
    )
    resolved_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    resolved_by_account_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="creator_suggestions_resolved_by_fkey", ondelete="SET NULL"),
        default=None,
    )
    undone_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    """When staff undid the merge this approved."""
    undone_by_account_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="creator_suggestions_undone_by_fkey", ondelete="SET NULL"),
        default=None,
    )

    @property
    def names(self) -> tuple[str, ...]:
        """The names the selected credits carry, once each."""
        return tuple(dict.fromkeys(credit["name"] for credit in self.selected_credits.values()))

    @property
    def parts(self) -> int:
        """How many separate things this asks for."""
        return sum(
            (
                self.display_name is not None,
                self.merge_creator_id is not None,
                len(self.handles),
                len(self.removed_handles),
                len(self.selected_credits),
            )
        )

    @property
    def approved_parts(self) -> int:
        if self.status is not SuggestionStatus.APPROVED:
            return 0
        declined = sum(handle["decision"] == "rejected" for handle in self.handles)
        return self.parts - declined - len(self.selected_credits) + len(self.approved_credit_ids)


if TYPE_CHECKING:
    from squid.core.accounts.models import Account
