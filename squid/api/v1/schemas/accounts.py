"""Account representations."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from squid.core.accounts.application.edits import AccountEditorSnapshot
from squid.core.accounts.domain import (
    IdentityProvider,
    IdentityRefresh,
    LinkReservation,
    ProfileLink,
    ProfileUpdate,
    avatar_url_for,
)
from squid.core.accounts.models import Account, AccountIdentity, AccountProfile
from squid.core.sentinel import UNSET


class ProfileLinkDetail(BaseModel):
    """One external link published on a creator profile."""

    model_config = ConfigDict(extra="forbid")

    label: str
    url: str

    @classmethod
    def from_domain(cls, link: ProfileLink) -> ProfileLinkDetail:
        return cls(label=link.label, url=link.url)


class AvatarDetail(BaseModel):
    """The linked identity a profile's avatar is rendered from."""

    model_config = ConfigDict(extra="forbid")

    identity_id: int
    provider: IdentityProvider
    url: str | None
    """Null when the provider cannot supply one yet, such as a Discord identity whose avatar
    hash has not been observed since it was linked.
    """


class IdentityDetail(BaseModel):
    """One identity linked to the caller's account.

    Use id when editing an identity. An account may have several identities from
    the same provider after a merge, so the provider alone does not identify it.
    """

    model_config = ConfigDict(extra="forbid")

    id: int
    provider: IdentityProvider
    subject: str
    display_name: str | None
    verified_at: Instant | None
    is_public: bool
    """Whether this identity appears on the account's public creator profile."""
    can_unlink: bool
    """False for the account's last identity it can sign in with, which unlinking refuses with 409."""

    @classmethod
    def from_domain(cls, identity: AccountIdentity, account: Account) -> IdentityDetail:
        assert identity.id is not None
        return cls(
            id=identity.id,
            provider=identity.provider,
            subject=identity.subject,
            display_name=identity.display_name,
            verified_at=identity.verified_at,
            is_public=identity.is_public,
            can_unlink=account.can_unlink(identity.id),
        )


class ProfileDetail(BaseModel):
    """The caller's own profile, including anything it has chosen to hide."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None
    bio: str | None
    pronouns: str | None
    links: list[ProfileLinkDetail]
    hidden: bool
    """Whether the public creator page is withheld. A hidden profile still serves its aliases and
    build credits, so builds stay attributable.
    """

    avatar: AvatarDetail | None

    @classmethod
    def from_domain(cls, profile: AccountProfile, identities: tuple[AccountIdentity, ...]) -> ProfileDetail:
        source = next(
            (identity for identity in identities if identity.id == profile.avatar_identity_id),
            None,
        )
        avatar = (
            None
            # ORM identity columns may still be None before flush.
            if source is None or source.id is None  # pyright: ignore[reportUnnecessaryComparison]
            else AvatarDetail(identity_id=source.id, provider=source.provider, url=avatar_url_for(source))
        )
        return cls(
            display_name=profile.display_name,
            bio=profile.bio,
            pronouns=profile.pronouns,
            links=[ProfileLinkDetail.from_domain(link) for link in profile.links],
            hidden=profile.hidden,
            avatar=avatar,
        )


class ProfileEditorDetail(ProfileDetail):
    revision: int

    @classmethod
    def from_snapshot(cls, snapshot: AccountEditorSnapshot) -> ProfileEditorDetail:
        profile = ProfileDetail.from_domain(snapshot.profile, snapshot.account.identities)
        return cls(**profile.model_dump(), revision=snapshot.account.revision)


class AccountDetail(BaseModel):
    """The caller's account, linked sign-in identities, and profile.

    Identities may include several entries from the same provider, or no entry from
    a particular provider. Clients should not assume the account has Discord linked.
    """

    model_config = ConfigDict(extra="forbid")

    id: UUID
    revision: int

    created_at: Instant | None
    discord_build_indexing_enabled: bool
    identities: list[IdentityDetail]
    profile: ProfileDetail

    @classmethod
    def from_domain(
        cls,
        account: Account,
        profile: AccountProfile,
    ) -> AccountDetail:
        assert account.public_account_id is not None
        return cls(
            id=account.public_account_id,
            revision=account.revision,
            created_at=account.created_at,
            discord_build_indexing_enabled=account.discord_build_indexing_enabled,
            identities=[IdentityDetail.from_domain(identity, account) for identity in account.identities],
            profile=ProfileDetail.from_domain(profile, account.identities),
        )


class BuildIndexingRequest(BaseModel):
    enabled: bool


class ProfileUpdateRequest(BaseModel):
    """A partial profile edit.

    Omitted fields remain unchanged. Null clears text and avatar fields, empties
    links, and sets hidden to false. Conversion uses model_fields_set to distinguish
    omission from an explicit null.
    """

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = None
    bio: str | None = None
    pronouns: str | None = None
    links: list[ProfileLinkDetail] | None = None
    hidden: bool | None = None
    avatar_identity_id: int | None = None

    def to_domain(self) -> ProfileUpdate:
        """Build the domain patch, distinguishing an omitted field from an explicit null."""
        present = self.model_fields_set
        return ProfileUpdate(
            display_name=self.display_name if "display_name" in present else UNSET,
            bio=self.bio if "bio" in present else UNSET,
            pronouns=self.pronouns if "pronouns" in present else UNSET,
            links=(
                tuple(ProfileLink(label=link.label, url=link.url) for link in self.links or ())
                if "links" in present
                else UNSET
            ),
            # `hidden` has no meaningful null: clearing it is setting it false.
            hidden=bool(self.hidden) if "hidden" in present else UNSET,
            avatar_identity_id=self.avatar_identity_id if "avatar_identity_id" in present else UNSET,
        )


class IdentityVisibilityRequest(BaseModel):
    """Whether one linked identity appears on the public creator profile."""

    model_config = ConfigDict(extra="forbid")

    public: bool


class MinecraftIdentityRefresh(BaseModel):
    """What re-reading the linked Minecraft name changed."""

    model_config = ConfigDict(extra="forbid")

    minecraft_uuid: str
    ign: str
    previous_ign: str | None
    renamed: bool
    claimed_creator_name: str | None
    """The creator credit now attributed to the caller under the current name."""
    retained_creator_names: tuple[str, ...]
    """Credits kept under previously verified names. A rename does not retract them."""
    contested_creator_name: str | None
    """Set when the current name is credited to a different account and was not taken."""
    pending_claim_id: int | None
    """The staff review opened for a contested name."""

    @classmethod
    def from_domain(cls, refresh: IdentityRefresh) -> MinecraftIdentityRefresh:
        return cls(
            minecraft_uuid=str(refresh.java_uuid),
            ign=refresh.current_name,
            previous_ign=refresh.previous_name,
            renamed=refresh.renamed,
            claimed_creator_name=None if refresh.claimed_alias is None else refresh.claimed_alias.name,
            retained_creator_names=refresh.retained_alias_names,
            contested_creator_name=None if refresh.contested_alias is None else refresh.contested_alias.name,
            pending_claim_id=None if refresh.opened_claim is None else refresh.opened_claim.id,
        )


class MinecraftLinkCodeRequest(BaseModel):
    """The code `/link` showed in game."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=32)


class MinecraftLinkPreview(BaseModel):
    """The Java player an in-game code would link, held for the caller until `expires_at`.

    Send `reservation_token` back with the consent to complete the link. Nobody else can
    redeem the code while it is held.
    """

    model_config = ConfigDict(extra="forbid")

    minecraft_uuid: UUID
    ign: str
    reservation_token: str
    expires_at: Instant

    @classmethod
    def from_domain(cls, reservation: LinkReservation) -> MinecraftLinkPreview:
        return cls(
            minecraft_uuid=reservation.preview.java_uuid,
            ign=reservation.preview.username,
            reservation_token=reservation.token,
            expires_at=reservation.expires_at,
        )


class MinecraftLinkRequest(BaseModel):
    """Consent to link the previewed player, naming the privacy notice version the user read."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=32)
    reservation_token: str = Field(min_length=1, max_length=128)
    privacy_notice_version: str = Field(min_length=1, max_length=64)


class MergeCodeDetail(BaseModel):
    """A new single-use merge code and its expiry.

    The account service stores only a digest. If the plaintext code is lost, create
    a replacement rather than trying to retrieve it.
    """

    model_config = ConfigDict(extra="forbid")

    code: str
    expires_at: Instant


class MergeRequest(BaseModel):
    """A merge code, redeemed by the account that will survive."""

    model_config = ConfigDict(extra="forbid")

    code: str
