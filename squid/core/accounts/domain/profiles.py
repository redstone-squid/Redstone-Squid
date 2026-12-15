"""Creator profile content and visibility rules.

ProfileUpdate distinguishes omitted fields from clearing. CreatorProfileRecord carries
private storage data; PublicCreatorProfile applies visibility before transport output.
Profile text is separate from CreatorAlias build credit: editing it never moves credit.
"""

import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit
from uuid import UUID

from whenever import Instant

from squid.core.accounts.domain.models import IdentityDetails, IdentityProvider
from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid.core.sentinel import UNSET
from squid.core.validation import FieldErrorCode, SimpleIssue, TooLong, TooLongParams, TooManyItems, TooManyItemsParams
from squid_i18n import Text, md_tr

MAX_PROFILE_LINKS: Final = 10
"""Maximum number of external links on one profile."""

MAX_LINK_LABEL_LENGTH: Final = 32
MAX_LINK_URL_LENGTH: Final = 2048
MAX_DISPLAY_NAME_LENGTH: Final = 64
MAX_BIO_LENGTH: Final = 500
MAX_PRONOUNS_LENGTH: Final = 40

PROFILE_LINK_SCHEMES: Final = frozenset({"https"})
"""Allowed schemes for public links. HTTPS excludes script and data URLs as well as
unencrypted navigation."""

JAVA_AVATAR_URL_TEMPLATE: Final = "https://mc-heads.net/avatar/{subject}"
"""Java heads derive from the UUID alone, so they need nothing stored."""

DISCORD_AVATAR_URL_TEMPLATE: Final = "https://cdn.discordapp.com/avatars/{subject}/{key}.png"
"""Discord needs the avatar hash, which only the gateway knows: see `AccountIdentity.avatar_key`."""


def _reject_control_characters(
    value: str, *, field_id: str, field_name: str | Text, allow_newlines: bool = False
) -> None:
    """Reject Unicode control and format characters, optionally allowing line breaks."""
    for character in value:
        if character in "\n\r" and allow_newlines:
            continue
        if unicodedata.category(character) in {"Cc", "Cf"}:
            field = field_name
            raise ValidationError(
                md_tr(
                    t"accounts-profile-control-characters = {field} may not contain control characters.",
                ),
                issues=(SimpleIssue(field=field_id, code=FieldErrorCode.INVALID_VALUE),),
            )


def _normalize_text(
    value: str | None, *, field_id: str, field_name: str | Text, limit: int, allow_newlines: bool = False
) -> str | None:
    """Normalize Unicode and trim a profile field; return None for blank or missing text."""
    if value is None:
        return None
    normalized = unicodedata.normalize("NFKC", value).strip()
    if not normalized:
        return None
    if len(normalized) > limit:
        field = field_name
        length = len(normalized)
        raise ValidationError(
            md_tr(
                t"accounts-profile-field-too-long = {field} may be at most {limit} characters, got {length}.",
            ),
            issues=(TooLong(field=field_id, params=TooLongParams(max_length=limit)),),
        )
    _reject_control_characters(normalized, field_id=field_id, field_name=field_name, allow_newlines=allow_newlines)
    return normalized


@dataclass(frozen=True, slots=True)
class ProfileLink:
    """One external link a creator publishes."""

    label: str
    url: str

    @classmethod
    def parse(cls, label: str, url: str, *, index: int | None = None) -> ProfileLink:
        """Build a validated link, adding `https://` to a URL without a scheme.

        Raises:
            ValidationError: Names which half is wrong.
        """
        label_field = "label" if index is None else f"links/{index}/label"
        url_field = "url" if index is None else f"links/{index}/url"
        clean_label = _normalize_text(
            label,
            field_id=label_field,
            field_name=tr(t"accounts-domain-profiles-link-label = Link label"),
            limit=MAX_LINK_LABEL_LENGTH,
        )
        if clean_label is None:
            raise ValidationError(
                tr(t"accounts-link-label-required = Every link needs a label."),
                issues=(SimpleIssue(field=label_field, code=FieldErrorCode.REQUIRED),),
            )
        clean_url = url.strip()
        # People paste addresses like "youtube.com/@someone"; a scheme they did type is kept,
        # so "http://" and "javascript:" are still refused below.
        if clean_url and "://" not in clean_url and ":" not in clean_url.split("/", 1)[0]:
            clean_url = f"https://{clean_url}"
        if not clean_url:
            raise ValidationError(
                tr(t"accounts-link-url-required = Every link needs a URL."),
                issues=(SimpleIssue(field=url_field, code=FieldErrorCode.REQUIRED),),
            )
        if len(clean_url) > MAX_LINK_URL_LENGTH:
            limit = MAX_LINK_URL_LENGTH
            raise ValidationError(
                md_tr(t"accounts-link-url-too-long = Link URLs may be at most {limit} characters."),
                issues=(TooLong(field=url_field, params=TooLongParams(max_length=limit)),),
            )
        _reject_control_characters(
            clean_url, field_id=url_field, field_name=tr(t"accounts-domain-profiles-link-url = Link URL")
        )
        parts = urlsplit(clean_url)
        if parts.scheme not in PROFILE_LINK_SCHEMES:
            scheme = parts.scheme or ""
            raise ValidationError(
                md_tr(
                    t"accounts-link-invalid-scheme = Links must be https URLs, got {scheme!r}.",
                ),
                issues=(SimpleIssue(field=url_field, code=FieldErrorCode.INVALID_VALUE),),
            )
        if not parts.hostname:
            raise ValidationError(
                tr(t"accounts-links-include-hostname = Links must include a hostname."),
                issues=(SimpleIssue(field=url_field, code=FieldErrorCode.INVALID_VALUE),),
            )
        if "@" in parts.netloc:
            # Credentials in the authority are the classic way to make a link read as one host
            # while resolving to another.
            raise ValidationError(
                tr(t"accounts-link-credentials-forbidden = Links may not carry credentials."),
                issues=(SimpleIssue(field=url_field, code=FieldErrorCode.INVALID_VALUE),),
            )
        return cls(label=clean_label, url=clean_url)


type Patch[T] = T | UNSET


@dataclass(frozen=True, slots=True)
class ProfileUpdate:
    """A partial profile edit, where clearing a field and omitting it are different requests."""

    display_name: Patch[str | None] = UNSET
    bio: Patch[str | None] = UNSET
    pronouns: Patch[str | None] = UNSET
    links: Patch[tuple[ProfileLink, ...]] = UNSET
    hidden: Patch[bool] = UNSET
    avatar_identity_id: Patch[int | None] = UNSET

    @property
    def is_empty(self) -> bool:
        """Whether this update would change nothing."""
        return all(
            value is UNSET
            for value in (self.display_name, self.bio, self.pronouns, self.links, self.hidden, self.avatar_identity_id)
        )

    def validated(self) -> ProfileUpdate:
        """Return an update with supplied text and links normalized and validated.

        Omitted fields remain UNSET. Empty text becomes None; links are re-parsed so
        constructing a ProfileLink directly cannot bypass URL validation.
        """
        changes: dict[str, object] = {}
        if self.display_name is not UNSET:
            changes["display_name"] = _normalize_text(
                self.display_name,
                field_id="display_name",
                field_name=tr(t"accounts-domain-profiles-display-name = Display name"),
                limit=MAX_DISPLAY_NAME_LENGTH,
            )
        if self.bio is not UNSET:
            changes["bio"] = _normalize_text(
                self.bio,
                field_id="bio",
                field_name=tr(t"accounts-domain-profiles-bio = Bio"),
                limit=MAX_BIO_LENGTH,
                allow_newlines=True,
            )
        if self.pronouns is not UNSET:
            changes["pronouns"] = _normalize_text(
                self.pronouns,
                field_id="pronouns",
                field_name=tr(t"accounts-domain-profiles-pronouns = Pronouns"),
                limit=MAX_PRONOUNS_LENGTH,
            )
        if self.links is not UNSET:
            links = tuple(self.links)
            if len(links) > MAX_PROFILE_LINKS:
                limit = MAX_PROFILE_LINKS
                count = len(links)
                raise ValidationError(
                    md_tr(
                        t"accounts-profile-link-limit = A profile may have at most {limit} links, got {count}.",
                    ),
                    issues=(TooManyItems(field="links", params=TooManyItemsParams(max_items=limit)),),
                )
            changes["links"] = tuple(ProfileLink.parse(link.label, link.url, index=i) for i, link in enumerate(links))
        return replace(self, **changes)  # type: ignore[arg-type]

    def apply(self, profile: AccountProfile) -> AccountProfile:
        """Apply the present fields to the profile and return it."""
        changes = {
            name: value
            for name, value in (
                ("display_name", self.display_name),
                ("bio", self.bio),
                ("pronouns", self.pronouns),
                ("links", self.links),
                ("hidden", self.hidden),
                ("avatar_identity_id", self.avatar_identity_id),
            )
            if value is not UNSET
        }
        for name, value in changes.items():
            setattr(profile, name, value)
        return profile


@dataclass(frozen=True, slots=True)
class CreditedAlias:
    """A creator name held by an account, with how many builds carry it."""

    name: str
    build_count: int = 0


# Minecraft names come before Discord ones because builds are credited by them.
_NAMING_PROVIDERS: Final = (IdentityProvider.JAVA, IdentityProvider.BEDROCK, IdentityProvider.DISCORD)


def account_name(
    display_name: str | None, aliases: Iterable[CreditedAlias], identities: Iterable[IdentityDetails]
) -> str | None:
    """What to call an account: its display name, else the name most of its builds credit, else an identity's name.

    Most people never choose a display name, so the catalogue's name for them comes first.
    """
    if display_name:
        return display_name
    alias = min(aliases, key=lambda alias: (-alias.build_count, alias.name), default=None)
    if alias is not None:
        return alias.name
    named = (identity for identity in identities if identity.display_name)
    identity = min(named, key=lambda identity: _NAMING_PROVIDERS.index(identity.provider), default=None)
    return None if identity is None else identity.display_name


@dataclass(frozen=True, slots=True)
class CreatorProfileRecord:
    """A creator's profile, identities, and credits before visibility is applied.

    Pass through PublicCreatorProfile.from_record before exposing this record publicly.
    """

    public_id: UUID
    account_id: int
    profile: AccountProfile
    identities: tuple[AccountIdentity, ...] = ()
    aliases: tuple[CreditedAlias, ...] = ()
    joined_at: Instant | None = None
    canonical_public_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class CreatorViewer:
    subscription_id: int | None
    is_self: bool


@dataclass(frozen=True, slots=True)
class PublicCreatorProfile:
    """What a stranger sees. Fields absent from a hidden profile are `None` or empty."""

    public_id: UUID
    hidden: bool
    aliases: tuple[CreditedAlias, ...] = ()
    canonical_public_id: UUID | None = None
    name: str | None = None
    """What to call the creator (`account_name`); null for a hidden profile."""
    display_name: str | None = None
    bio: str | None = None
    pronouns: str | None = None
    links: tuple[ProfileLink, ...] = ()
    avatar_url: str | None = None
    joined_at: Instant | None = None
    identities: tuple[IdentityDetails, ...] = ()

    viewer: CreatorViewer | None = None

    @property
    def was_redirected(self) -> bool:
        """Whether the requested public identifier belonged to a merged account."""
        return self.canonical_public_id is not None and self.canonical_public_id != self.public_id

    @classmethod
    def from_record(cls, record: CreatorProfileRecord) -> PublicCreatorProfile:
        """Return the public view of a creator profile.

        A hidden profile exposes only its public ID and redirect. Other profile fields are omitted. Visible
        profiles include only public identities, including when choosing an avatar.
        """
        aliases = record.aliases
        if record.profile.hidden:
            return cls(
                public_id=record.public_id,
                hidden=True,
                aliases=(),
                canonical_public_id=record.canonical_public_id,
            )

        visible = tuple(identity for identity in record.identities if identity.is_public)
        avatar_source = next(
            (identity for identity in visible if identity.id == record.profile.avatar_identity_id),
            None,
        )
        # A hidden identity must not leak through its own avatar: a Java head is the UUID, and a
        # Discord avatar URL is the snowflake.
        avatar_url = None if avatar_source is None else avatar_url_for(avatar_source)
        identities = tuple(
            IdentityDetails(provider=identity.provider, subject=identity.subject, display_name=identity.display_name)
            for identity in visible
        )
        return cls(
            public_id=record.public_id,
            hidden=False,
            aliases=aliases,
            canonical_public_id=record.canonical_public_id,
            name=account_name(record.profile.display_name, aliases, identities),
            display_name=record.profile.display_name,
            bio=record.profile.bio,
            pronouns=record.profile.pronouns,
            links=record.profile.links,
            avatar_url=avatar_url,
            joined_at=record.joined_at,
            identities=identities,
        )


def avatar_url_for(identity: AccountIdentity) -> str | None:
    """Return the rendered avatar for *identity*, or `None` when the provider cannot supply one."""
    match identity.provider:
        case IdentityProvider.JAVA:
            return JAVA_AVATAR_URL_TEMPLATE.format(subject=identity.subject)
        case IdentityProvider.DISCORD:
            if identity.avatar_key is None:
                return None
            return DISCORD_AVATAR_URL_TEMPLATE.format(subject=identity.subject, key=identity.avatar_key)
        case IdentityProvider.BEDROCK:
            return None


if TYPE_CHECKING:
    from squid.core.accounts.models import AccountIdentity, AccountProfile
