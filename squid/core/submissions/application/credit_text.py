"""Compact credit input for text-only clients; unchanged entries retain their evidence."""

from collections.abc import Sequence

from squid.core.builds.domain.credits import Credit, CreditedName, CreditKind, CreditRole, NoOne, ProviderIdentity
from squid.core.errors import ValidationError

_PREFIXES = {"discord": CreditKind.DISCORD, "java": CreditKind.MINECRAFT_JAVA, "bedrock": CreditKind.MINECRAFT_BEDROCK}
# The colon keeps a plain name such as "Unknown" a name.
_NO_ONE = {"unknown:": CreditKind.UNKNOWN, "common:": CreditKind.COMMON}


def format_credit(credit: Credit) -> str:
    reference = credit.name
    if isinstance(credit.who, NoOne):
        reference = next(token for token, kind in _NO_ONE.items() if kind is credit.kind)
    elif isinstance(who := credit.who, ProviderIdentity):
        prefix = next(key for key, kind in _PREFIXES.items() if kind is who.kind)
        identifier = who.subject or who.username or who.name
        reference = f"{prefix}:{identifier}"
        if identifier != who.name:
            reference += f" ({who.name})"
    if credit.display_role is not None:
        return f"{reference} | {credit.role.value} | {credit.display_role}"
    return reference if credit.role is CreditRole.CREATOR else f"{reference} | {credit.role.value}"


def parse_credit_lines(text: str, previous: Sequence[Credit] = ()) -> list[Credit]:
    """Accept a name, provider reference, `unknown:` or `common:`, optionally followed by category and display role."""
    retained = {format_credit(credit): credit for credit in previous}
    credits: list[Credit] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line in retained:
            credits.append(retained[line])
            continue
        reference, _, role_and_label = line.partition(" | ")
        role_text, _, display_role = role_and_label.partition(" | ")
        try:
            role = CreditRole(role_text or "creator")
        except ValueError as error:
            message = "Choose creator, designer, layout, or contributor after ' | '."
            raise ValidationError(message) from error
        if (no_one := _NO_ONE.get(reference)) is not None:
            credits.append(Credit(who=NoOne(no_one), role=role, display_role=display_role or None))
            continue
        prefix, colon, identifier = reference.partition(":")
        kind = _PREFIXES.get(prefix) if colon else None
        if kind is None:
            credits.append(Credit(who=CreditedName(reference), role=role, display_role=display_role or None))
            continue
        identifier, label_separator, label = identifier.partition(" (")
        name = label.removesuffix(")") if label_separator else identifier
        is_subject = (
            identifier.isascii() and identifier.isdecimal()
            if kind is not CreditKind.MINECRAFT_JAVA
            else "-" in identifier
        )
        credits.append(
            Credit(
                who=ProviderIdentity(
                    kind=kind,
                    name=name,
                    subject=identifier if is_subject else None,
                    username=None if is_subject else identifier.removeprefix("@"),
                ),
                role=role,
                display_role=display_role or None,
            )
        )
    return credits
