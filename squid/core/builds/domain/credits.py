"""Typed build attribution, independently of account ownership and identity verification."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from uuid import UUID

from squid.core.errors import JSONValue, ValidationError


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


@dataclass(frozen=True, slots=True, kw_only=True)
class Credit:
    """A credited name or provider identity and the evidence for its build contribution.

    Names and usernames are snapshots, never proof that two references identify the
    same person. A provider subject is a Discord ID, Java UUID, or Bedrock XUID when
    known. Account ownership is resolved separately from these attribution claims.
    """

    name: str
    kind: CreditKind = CreditKind.NAME
    username: str | None = None
    subject: str | None = None
    role: CreditRole = CreditRole.CREATOR
    display_role: str | None = None
    attribution: CreditAttribution = CreditAttribution.EXPLICIT
    source_message_id: int | None = None
    proposed_account_id: UUID | None = None
    name_id: int | None = field(default=None, compare=False)
    credit_id: UUID | None = field(default=None, compare=False)
    account_id: UUID | None = field(default=None, compare=False)
    """The public ID of the account the credit resolves to, filled on load."""

    def __post_init__(self) -> None:
        name = self.name.strip()
        if not name or len(name) > 255:
            msg = "A credit needs a name of 1-255 characters."
            raise ValidationError(msg)
        object.__setattr__(self, "name", name)
        if self.display_role is not None:
            display_role = self.display_role.strip()
            if not display_role or len(display_role) > 100 or len(display_role.splitlines()) != 1:
                msg = "A display role needs one line of 1-100 characters."
                raise ValidationError(msg)
            object.__setattr__(self, "display_role", display_role)
        if self.username is not None:
            username = self.username.strip()
            if not username or len(username) > 255 or self.kind is CreditKind.NAME:
                msg = "A username requires a provider-specific credit."
                raise ValidationError(msg)
            object.__setattr__(self, "username", username)
        if self.subject is not None:
            if self.kind is CreditKind.NAME:
                msg = "A generic name cannot carry a provider subject."
                raise ValidationError(msg)
            if self.kind is not CreditKind.MINECRAFT_JAVA and (
                not self.subject.isascii() or not self.subject.isdecimal()
            ):
                msg = "The credit's provider subject is invalid."
                raise ValidationError(msg)
            try:
                subject = str(UUID(self.subject)) if self.kind is CreditKind.MINECRAFT_JAVA else str(int(self.subject))
                if self.kind is not CreditKind.MINECRAFT_JAVA and int(subject) <= 0:
                    msg = "The credit's provider subject is invalid."
                    raise ValidationError(msg)
            except ValueError as error:
                msg = "The credit's provider subject is invalid."
                raise ValidationError(msg) from error
            object.__setattr__(self, "subject", subject)
        if self.source_message_id is not None and (
            isinstance(self.source_message_id, bool) or self.source_message_id <= 0
        ):
            msg = "A credit source message ID must be positive."
            raise ValidationError(msg)
        if self.attribution is CreditAttribution.ASSUMED_SENDER and (
            self.kind is not CreditKind.DISCORD or self.subject is None or self.source_message_id is None
        ):
            msg = "Sender attribution requires a Discord ID and source message."
            raise ValidationError(msg)

    def to_json(self, *, include_id: bool = True) -> dict[str, JSONValue]:
        return {
            **({"credit_id": str(self.credit_id)} if include_id and self.credit_id is not None else {}),
            **({"proposed_account_id": str(self.proposed_account_id)} if self.proposed_account_id else {}),
            "kind": self.kind.value,
            "name": self.name,
            "username": self.username,
            "subject": self.subject,
            "role": self.role.value,
            **({"display_role": self.display_role} if self.display_role is not None else {}),
            "attribution": self.attribution.value,
            # A string, because browsers round numbers this large.
            "source_message_id": None if self.source_message_id is None else str(self.source_message_id),
        }

    def public(self) -> Credit:
        """This credit for someone who may not see who it identifies.

        Leaves out the provider subject, username and proposed account; `restore_credits` puts
        them back when the credit comes back unchanged apart from its role.
        """
        return replace(
            self,
            username=None,
            subject=None,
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
        message_id = value.get("source_message_id")
        if isinstance(message_id, str) and message_id.isascii() and message_id.isdecimal():
            message_id = int(message_id)
        display_role = value.get("display_role")
        if (
            not isinstance(name, str)
            or (credit_id is not None and not isinstance(credit_id, str))
            or (proposed is not None and not isinstance(proposed, str))
            or (username is not None and not isinstance(username, str))
            or (subject is not None and not isinstance(subject, str))
            or (display_role is not None and not isinstance(display_role, str))
            or (message_id is not None and (not isinstance(message_id, int) or isinstance(message_id, bool)))
        ):
            msg = "Invalid credit values."
            raise ValidationError(msg)
        try:
            return cls(
                name=name,
                credit_id=UUID(credit_id) if credit_id is not None else None,
                proposed_account_id=UUID(proposed) if proposed is not None else None,
                kind=CreditKind(value.get("kind", "name")),
                username=username,
                subject=subject,
                role=CreditRole(value.get("role", "creator")),
                display_role=display_role,
                attribution=CreditAttribution(value.get("attribution", "explicit")),
                source_message_id=message_id,
            )
        except (TypeError, ValueError) as error:
            msg = "Invalid credit kind, role, or attribution."
            raise ValidationError(msg) from error


def name_credits(names: Iterable[str], *, legacy: bool = False) -> list[Credit]:
    """Preserve untyped names without guessing a provider or merging identities."""
    attribution = CreditAttribution.LEGACY if legacy else CreditAttribution.EXPLICIT
    return [Credit(name=name, attribution=attribution) for name in dict.fromkeys(names) if name.strip()]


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
