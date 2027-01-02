"""Typed build attribution, independently of account ownership and identity verification."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Required, TypedDict
from uuid import UUID

from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema, core_schema

from squid.core.creators.domain.platforms import Platform
from squid.core.errors import JSONValue, ValidationError
from squid.core.snowflake import DELETED_DISCORD_USER_ID, OPTIONAL_SNOWFLAKE, Snowflake


class CreditKind(StrEnum):
    """What a credit names. A platform has the same value here as in `IdentityProvider`."""

    NAME = "name"
    DISCORD = "discord"
    JAVA = "java"
    BEDROCK = "bedrock"
    UNKNOWN = "unknown"
    COMMON = "common"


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
        if self.kind not in _PROVIDERS:
            msg = "A provider identity needs a provider kind."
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
            if self.kind is CreditKind.DISCORD and self.subject == str(DELETED_DISCORD_USER_ID):
                msg = "Discord's shared ID for deleted accounts identifies no one."
                raise ValidationError(msg)

    def _checked_subject(self, subject: str) -> str:
        java = self.kind is CreditKind.JAVA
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


@dataclass(frozen=True, slots=True)
class NoOne:
    """A credit to no one in particular: the creator is `UNKNOWN`, or the design is `COMMON`.

    It shows on builds and as a record holder under a fixed name, but it is not a creator:
    it has no page, is never counted or grouped as a person, and no account can own it.
    """

    kind: CreditKind

    def __post_init__(self) -> None:
        if self.kind not in NO_ONE_KINDS:
            msg = "Only unknown and common credits name no one."
            raise ValidationError(msg)

    @property
    def name(self) -> str:
        return _NAMES[self.kind]


_PROVIDERS = frozenset({CreditKind.DISCORD, CreditKind.JAVA, CreditKind.BEDROCK})
_NAMES = {CreditKind.UNKNOWN: "Unknown", CreditKind.COMMON: "Common design"}
NO_ONE_KINDS = frozenset(_NAMES)
"""Kinds of credit that name no one, for queries over stored rows."""

type Creditee = CreditedName | ProviderIdentity | NoOne
"""Who a credit names."""


def read_creditee(kind: CreditKind, name: str, *, username: str | None = None, subject: str | None = None) -> Creditee:
    """Build a creditee from the flat fields stored and sent for every credit.

    `name` is ignored for a credit to no one. A Discord reference to the ID Discord shares
    among deleted accounts becomes an unknown creator.
    """
    if kind not in _PROVIDERS:
        if username is not None or subject is not None:
            msg = "Only a provider identity can carry a username or ID."
            raise ValidationError(msg)
        return CreditedName(name) if kind is CreditKind.NAME else NoOne(kind)
    if kind is CreditKind.DISCORD and subject is not None and subject.strip() == str(DELETED_DISCORD_USER_ID):
        return NoOne(CreditKind.UNKNOWN)
    return ProviderIdentity(kind=kind, name=name, username=username, subject=subject)


@dataclass(frozen=True, slots=True)
class HandleText:
    """An account or link as someone typed it. `Handle.parse` reads it; a web address needs no platform."""

    text: str
    platform: Platform | None = None


@dataclass(frozen=True, slots=True)
class CreditDetails:
    """What the author of a draft or edit knows about a credited person besides their name.

    Saving the build files it as a suggestion for staff. The stored credit does not keep it.
    """

    handles: tuple[HandleText, ...]
    source: str = ""
    """How the author knows."""

    def __post_init__(self) -> None:
        if not 1 <= len(self.handles) <= 10 or any(not 1 <= len(row.text) <= 2048 for row in self.handles):
            msg = "A credit's details need 1-10 accounts or links."
            raise ValidationError(msg)
        if len(self.source) > 1000:
            msg = "How you know must fit in 1000 characters."
            raise ValidationError(msg)

    @classmethod
    def from_json(cls, value: object) -> CreditDetails:
        source = value.get("source", "") if isinstance(value, Mapping) else None
        handles = value.get("handles") if isinstance(value, Mapping) else None
        if not isinstance(handles, list) or not isinstance(source, str):
            msg = "A credit's details must list accounts or links."
            raise ValidationError(msg)
        try:
            rows = tuple(
                HandleText(row["text"].strip(), None if row["platform"] is None else Platform(row["platform"]))
                for row in handles
            )
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            msg = "Invalid account or link."
            raise ValidationError(msg) from error
        return cls(rows, source.strip())

    def to_json(self) -> dict[str, JSONValue]:
        return {
            "handles": [
                {"text": row.text, "platform": None if row.platform is None else row.platform.value}
                for row in self.handles
            ],
            "source": self.source,
        }


class HandleTextFields(TypedDict):
    text: str
    platform: Platform | None


class CreditDetailsFields(TypedDict, total=False):
    handles: Required[list[HandleTextFields]]
    source: str


class CreditFields(TypedDict, total=False):
    """A credit's JSON, with who it names flattened beside the contribution."""

    credit_id: UUID
    proposed_creator_id: UUID
    kind: CreditKind
    name: Required[str]
    username: str | None
    subject: str | None
    role: CreditRole
    display_role: str
    attribution: CreditAttribution
    source_message_id: Snowflake | None
    details: CreditDetailsFields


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
    proposed_creator_id: UUID | None = None
    details: CreditDetails | None = None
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
        if isinstance(self.who, NoOne) and (self.proposed_creator_id is not None or self.details is not None):
            msg = "No creator can own a credit to no one."
            raise ValidationError(msg)
        # A deleted account's post is still assumed to be its sender's, who is unknown.
        sender = self.who == NoOne(CreditKind.UNKNOWN) or (
            isinstance(self.who, ProviderIdentity)
            and self.who.kind is CreditKind.DISCORD
            and self.who.subject is not None
        )
        if self.attribution is CreditAttribution.ASSUMED_SENDER and (not sender or self.source_message_id is None):
            msg = "Sender attribution requires a Discord ID, or an unknown sender, and a source message."
            raise ValidationError(msg)

    @classmethod
    def __get_pydantic_core_schema__(cls, source: object, handler: GetCoreSchemaHandler) -> CoreSchema:
        # Models carry credits in the flat JSON of `to_json`, not as nested dataclasses.
        return core_schema.no_info_plain_validator_function(
            lambda value: value if isinstance(value, Credit) else Credit.from_json(value),
            json_schema_input_schema=handler.generate_schema(CreditFields),
            serialization=core_schema.plain_serializer_function_ser_schema(lambda credit: credit.to_json()),
        )

    @property
    def name(self) -> str:
        return self.who.name

    @property
    def kind(self) -> CreditKind:
        return self.who.kind

    def to_json(self, *, include_id: bool = True) -> dict[str, JSONValue]:
        return {
            **({"credit_id": str(self.credit_id)} if include_id and self.credit_id is not None else {}),
            **({"proposed_creator_id": str(self.proposed_creator_id)} if self.proposed_creator_id else {}),
            "kind": self.kind.value,
            "name": self.name,
            "username": self.who.username if isinstance(self.who, ProviderIdentity) else None,
            "subject": self.who.subject if isinstance(self.who, ProviderIdentity) else None,
            "role": self.role.value,
            **({"display_role": self.display_role} if self.display_role is not None else {}),
            "attribution": self.attribution.value,
            "source_message_id": OPTIONAL_SNOWFLAKE.dump_python(self.source_message_id, mode="json"),
            **({"details": self.details.to_json()} if self.details is not None else {}),
        }

    def public(self) -> Credit:
        """This credit for someone who may not see who it identifies.

        Leaves out the provider subject, username, proposed creator and details; `restore_credits` puts
        them back when the credit comes back unchanged apart from its role.
        """
        return replace(
            self,
            who=replace(self.who, username=None, subject=None) if isinstance(self.who, ProviderIdentity) else self.who,
            proposed_creator_id=None,
            details=None,
            attribution=CreditAttribution.EXPLICIT,
        )

    @classmethod
    def from_json(cls, value: object) -> Credit:
        """Decode a credit without accepting coercions of names or numeric identifiers."""
        if not isinstance(value, Mapping):
            msg = "A credit must be an object."
            raise ValidationError(msg)
        name = value.get("name")
        username = value.get("username")
        subject = value.get("subject")
        credit_id = value.get("credit_id")
        proposed = value.get("proposed_creator_id")
        display_role = value.get("display_role")
        details = value.get("details")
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
                proposed_creator_id=UUID(proposed) if proposed is not None else None,
                role=CreditRole(value.get("role", "creator")),
                display_role=display_role,
                attribution=CreditAttribution(value.get("attribution", "explicit")),
                source_message_id=OPTIONAL_SNOWFLAKE.validate_python(value.get("source_message_id")),
                details=None if details is None else CreditDetails.from_json(details),
            )
        except (TypeError, ValueError) as error:
            msg = "Invalid credit kind, role, attribution, or source message."
            raise ValidationError(msg) from error


def name_credits(names: Iterable[str]) -> list[Credit]:
    """Preserve untyped names without guessing a provider or merging identities."""
    return [Credit(who=CreditedName(name)) for name in dict.fromkeys(names) if name.strip()]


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
