"""Typed build attribution, independently of account ownership and identity verification."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from uuid import UUID

from squid.core.errors import JSONValue, ValidationError
from squid.core.snowflake import OPTIONAL_SNOWFLAKE, Snowflake


class CreditKind(StrEnum):
    """The namespace of an observed creator reference."""

    NAME = "name"
    DISCORD = "discord"
    MINECRAFT_JAVA = "minecraft_java"
    MINECRAFT_BEDROCK = "minecraft_bedrock"


class CreditRole(StrEnum):
    """How the credited party contributed to the build."""

    CREATOR = "creator"
    DESIGNER = "designer"
    LAYOUT = "layout"
    CONTRIBUTOR = "contributor"


class CreditAttribution(StrEnum):
    """How the attribution was obtained."""

    EXPLICIT = "explicit"
    ASSUMED_SENDER = "assumed_sender"
    CONFIRMED = "confirmed"
    LEGACY = "legacy"


def _checked_name(name: str) -> str:
    name = name.strip()
    if not name or len(name) > 255:
        msg = "A credit needs a name of 1-255 characters."
        raise ValidationError(msg)
    return name


@dataclass(frozen=True, slots=True)
class CreditedName:
    """A name as the source spelled it. It never proves two credits are the same person."""

    name: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _checked_name(self.name))

    @property
    def kind(self) -> CreditKind:
        return CreditKind.NAME


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderIdentity:
    """A Discord, Minecraft Java, or Minecraft Bedrock reference.

    `subject` is the provider's stable ID when known: a Discord ID, Java UUID, or Bedrock
    XUID. `name` and `username` are snapshots of what the source showed.
    """

    kind: CreditKind
    name: str
    username: str | None = None
    subject: str | None = None

    def __post_init__(self) -> None:
        if self.kind is CreditKind.NAME:
            msg = "A generic name cannot carry a provider identity."
            raise ValidationError(msg)
        object.__setattr__(self, "name", _checked_name(self.name))
        if self.username is not None:
            username = self.username.strip()
            if not username or len(username) > 255:
                msg = "A credited username needs 1-255 characters."
                raise ValidationError(msg)
            object.__setattr__(self, "username", username)
        if self.subject is not None:
            object.__setattr__(self, "subject", self._checked_subject(self.subject))

    def _checked_subject(self, subject: str) -> str:
        java = self.kind is CreditKind.MINECRAFT_JAVA
        if not java and (not subject.isascii() or not subject.isdecimal()):
            msg = "The credit's provider subject is invalid."
            raise ValidationError(msg)
        try:
            checked = str(UUID(subject)) if java else str(int(subject))
        except ValueError as error:
            msg = "The credit's provider subject is invalid."
            raise ValidationError(msg) from error
        if not java and int(checked) <= 0:
            msg = "The credit's provider subject is invalid."
            raise ValidationError(msg)
        return checked


type Creditee = CreditedName | ProviderIdentity
"""Who a credit names."""


def read_creditee(kind: CreditKind, name: str, *, username: str | None = None, subject: str | None = None) -> Creditee:
    """Build a creditee from the flat fields stored and sent for every credit."""
    if kind is CreditKind.NAME:
        if username is not None or subject is not None:
            msg = "A generic name cannot carry a provider identity."
            raise ValidationError(msg)
        return CreditedName(name)
    return ProviderIdentity(kind=kind, name=name, username=username, subject=subject)


@dataclass(frozen=True, slots=True, kw_only=True)
class Credit:
    """A contribution to a build, who it names, and the evidence for it.

    Account ownership is resolved separately from these attribution claims.
    """

    who: Creditee
    role: CreditRole = CreditRole.CREATOR
    display_role: str | None = None
    attribution: CreditAttribution = CreditAttribution.EXPLICIT
    source_message_id: Snowflake | None = None
    proposed_account_id: UUID | None = None
    name_id: int | None = field(default=None, compare=False)
    credit_id: UUID | None = field(default=None, compare=False)
    account_id: UUID | None = field(default=None, compare=False)
    """The public ID of the account the credit resolves to, filled on load."""

    def __post_init__(self) -> None:
        if self.display_role is not None:
            display_role = self.display_role.strip()
            if not display_role or len(display_role) > 100 or len(display_role.splitlines()) != 1:
                msg = "A display role needs one line of 1-100 characters."
                raise ValidationError(msg)
            object.__setattr__(self, "display_role", display_role)
        if self.source_message_id is not None and (
            isinstance(self.source_message_id, bool) or self.source_message_id <= 0
        ):
            msg = "A credit source message ID must be positive."
            raise ValidationError(msg)
        if self.attribution is CreditAttribution.ASSUMED_SENDER and (
            not isinstance(self.who, ProviderIdentity)
            or self.who.kind is not CreditKind.DISCORD
            or self.who.subject is None
            or self.source_message_id is None
        ):
            msg = "Sender attribution requires a Discord ID and source message."
            raise ValidationError(msg)

    @property
    def name(self) -> str:
        return self.who.name

    @property
    def kind(self) -> CreditKind:
        return self.who.kind

    def to_json(self, *, include_id: bool = True) -> dict[str, JSONValue]:
        return {
            **({"credit_id": str(self.credit_id)} if include_id and self.credit_id is not None else {}),
            **({"proposed_account_id": str(self.proposed_account_id)} if self.proposed_account_id else {}),
            "kind": self.kind.value,
            "name": self.name,
            "username": self.who.username if isinstance(self.who, ProviderIdentity) else None,
            "subject": self.who.subject if isinstance(self.who, ProviderIdentity) else None,
            "role": self.role.value,
            **({"display_role": self.display_role} if self.display_role is not None else {}),
            "attribution": self.attribution.value,
            "source_message_id": OPTIONAL_SNOWFLAKE.dump_python(self.source_message_id, mode="json"),
        }

    def public(self) -> Credit:
        """This credit for someone who may not see who it identifies.

        Leaves out the provider subject, username and proposed account; `restore_credits` puts
        them back when the credit comes back unchanged apart from its role.
        """
        return replace(
            self,
            who=replace(self.who, username=None, subject=None) if isinstance(self.who, ProviderIdentity) else self.who,
            proposed_account_id=None,
            attribution=CreditAttribution.EXPLICIT
            if self.attribution is CreditAttribution.ASSUMED_SENDER
            else self.attribution,
        )

    @classmethod
    def from_json(cls, value: Mapping[str, JSONValue]) -> Credit:
        """Decode a credit without accepting coercions of names or numeric identifiers."""
        name = value.get("name")
        username = value.get("username")
        subject = value.get("subject")
        credit_id = value.get("credit_id")
        proposed = value.get("proposed_account_id")
        display_role = value.get("display_role")
        if (
            not isinstance(name, str)
            or (credit_id is not None and not isinstance(credit_id, str))
            or (proposed is not None and not isinstance(proposed, str))
            or (username is not None and not isinstance(username, str))
            or (subject is not None and not isinstance(subject, str))
            or (display_role is not None and not isinstance(display_role, str))
        ):
            msg = "Invalid credit values."
            raise ValidationError(msg)
        try:
            return cls(
                who=read_creditee(CreditKind(value.get("kind", "name")), name, username=username, subject=subject),
                credit_id=UUID(credit_id) if credit_id is not None else None,
                proposed_account_id=UUID(proposed) if proposed is not None else None,
                role=CreditRole(value.get("role", "creator")),
                display_role=display_role,
                attribution=CreditAttribution(value.get("attribution", "explicit")),
                source_message_id=OPTIONAL_SNOWFLAKE.validate_python(value.get("source_message_id")),
            )
        except (TypeError, ValueError) as error:
            msg = "Invalid credit kind, role, attribution, or source message."
            raise ValidationError(msg) from error


def name_credits(names: Iterable[str], *, legacy: bool = False) -> list[Credit]:
    """Preserve untyped names without guessing a provider or merging identities."""
    attribution = CreditAttribution.LEGACY if legacy else CreditAttribution.EXPLICIT
    return [Credit(who=CreditedName(name), attribution=attribution) for name in dict.fromkeys(names) if name.strip()]


def creator_names(credits: Iterable[Credit]) -> list[str]:
    """The compatibility display of primary creator and designer credits."""
    return list(
        dict.fromkeys(credit.name for credit in credits if credit.role in {CreditRole.CREATOR, CreditRole.DESIGNER})
    )


def restore_credits(edited: Iterable[Credit], stored: Iterable[Credit]) -> tuple[Credit, ...]:
    """`edited`, with each stored credit that came back in its public form restored.

    A restored credit keeps its edited role and display role. Credits edited in any other
    way, or sent with their identity, stay as sent, except that an edit never changes a
    stored credit's source message.
    """
    by_id = {credit.credit_id: credit for credit in stored if credit.credit_id is not None}

    def restored(credit: Credit) -> Credit:
        original = by_id.get(credit.credit_id) if credit.credit_id is not None else None
        if original is None:
            return credit
        credit = replace(credit, source_message_id=original.source_message_id)
        role = {"role": credit.role, "display_role": credit.display_role}
        return replace(original, **role) if replace(original.public(), **role) == credit else credit

    return tuple(map(restored, edited))


def read_credits(value: JSONValue) -> list[Credit]:
    """Validate a structured credit list at form and persistence boundaries."""
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        message = "Credits must be a list of identity references."
        raise ValidationError(message)
    return [Credit.from_json(item) for item in value if isinstance(item, dict)]
