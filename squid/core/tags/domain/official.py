"""The official tags, as git declares them.

Official tags are the shared vocabulary of door patterns and restrictions. Titles and records give
some of them meaning, so their definitions live in `squid.core.tags.official` rather than being
edited at runtime. A deploy syncs that module into `tag_definitions`
(`squid.core.tags.infrastructure.official`). The database still owns what does not change
behaviour: row ids, slugs and assignments, plus aliases added by staff.

Code finds tags with a meaning by asking `OfficialTags`, by trait or expansion kind, never by
display name or a hard-coded key.
"""

import hashlib
import json
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from enum import StrEnum
from functools import cached_property

from squid.core.errors import ConfigurationError
from squid.core.tags.domain.blocks import BlockRule
from squid.core.tags.domain.models import PatternGroup, RecordOperator, TagSemanticKind, TagValueType
from squid.core.versions.domain import Edition
from squid_i18n import current_localization

TITLE_GRAMMAR_REVISION = 2
"""Bump when a change to the title rules should rebuild stored titles on the next sync."""


_UNSTORED_FIELDS = frozenset(
    {"family", "translated_descriptions", "implies", "incompatible", "blocks", "block_kinds", "record_kinds"}
)
"""Fields that neither a tag's rows nor a build's title read. Titles do read what a tag implies, which is added back."""

_NON_RECORD_FIELDS = (_UNSTORED_FIELDS - {"incompatible"}) | {
    "applies_to",
    "aliases",
    "description",
    "group",
    "query_name",
    "rules_anchor",
}
"""Fields that no record's competitors or title depend on, or that are added back for one build kind."""


type Translations = tuple[tuple[str, str], ...]
"""One text in other languages, as pairs of locale and wording."""


def _translated(text: str, translations: Translations) -> str:
    return dict(translations).get(current_localization().locale or "en", text)


class Trait(StrEnum):
    """A behaviour that code attaches to an official tag."""

    IMPLICIT = "implicit"
    """The default pattern, which titles leave unsaid."""
    TRAPDOOR = "trapdoor"
    """Makes a door a trapdoor. People think of these as a kind of door, so it isn't counted as a restriction."""
    TILEABLE = "tileable"
    """Rules out inferring that a parameterized door is expandable."""


class Expansion(StrEnum):
    """How far a door expands. Each kind names exactly one official tag."""

    EXPANDABLE = "expandable"
    """Expandable, without saying whether finitely or infinitely."""
    INFINITE = "infinite"
    FINITE = "finite"


@dataclass(frozen=True, slots=True)
class Implication:
    """A tag that another one implies only on some build kinds, as seamless implies flush for extenders."""

    key: str
    kinds: tuple[str, ...] = field(kw_only=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class OfficialFamily:
    """Restriction tiers explained together, such as Super, Full, Semi and Quart Seamless.

    A family may hold several tier chains, as the hipster family holds floor, ceiling and wall.

    Attributes:
        description: Plain text introducing the family; each tier describes itself.
    """

    key: str
    name: str
    description: str
    translations: Translations = ()
    translated_descriptions: Translations = ()

    @property
    def label(self) -> str:
        """The name in the reader's language."""
        return _translated(self.name, self.translations)

    @property
    def explanation(self) -> str:
        """The description in the reader's language."""
        return _translated(self.description, self.translated_descriptions)


@dataclass(frozen=True, slots=True, kw_only=True)
class OfficialTag:
    """One official tag definition.

    Attributes:
        key: The stable key code and the database refer to the tag by.
        restriction: The restriction type, such as "wiring-placement". Patterns have none.
        rank: Precedence within the tag's title section; lower comes first. Unranked tags
            follow ranked ones alphabetically.
        applies_to: The build kinds the tag may be used on.
        record_kinds: The build kinds that get records of their own for this restriction, or None for all.
        edition: The only edition the tag applies to, or None for both.
        opposite: What builds without the tag may have, as titles write it after `incl.`, preferred first.
            Left empty, `No Observers` gives `Observers`.
        aliases: Alternate names that resolve to the tag. Staff may add more at runtime.
        translations: The name in other languages.
        implies: Tags that are true of every build with this one, such as the next weaker tier. Chains are followed.
        family: The family whose tiers this restriction is explained with. It implies nothing by itself.
        orientation: Replaces the orientation in titles, as "Hipster" does for a floor hipster
            door. Only a trapdoor also replaces "Skydoor".
        blocks: The rule that lets a schematic decide the tag, when its blocks alone can.
        block_kinds: The build kinds whose schematics `blocks` is checked on, or None for all the tag applies to.
        archived: A retired tag. Its row stays so builds and links keep resolving.
    """

    key: str
    name: str
    kind: TagSemanticKind
    group: PatternGroup | None = None
    restriction: str | None = None
    rank: int | None = None
    record: RecordOperator | None = None
    value_type: TagValueType = TagValueType.NONE
    render_template: str = "{name}"
    query_name: str | None = None
    canonical_unit: str | None = None
    display_unit: str | None = None
    numeric_step: Decimal | None = None
    applies_to: tuple[str, ...] = ()
    record_kinds: tuple[str, ...] | None = None
    edition: Edition | None = None
    description: str | None = None
    rules_anchor: str | None = None
    opposite: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    translations: Translations = ()
    translated_descriptions: Translations = ()
    family: OfficialFamily | None = None
    implies: tuple[str | Implication, ...] = ()
    incompatible: tuple[str, ...] = ()
    traits: frozenset[Trait] = field(default_factory=frozenset)
    expansion: Expansion | None = None
    orientation: str | None = None
    blocks: BlockRule | None = None
    block_kinds: tuple[str, ...] | None = None
    archived: bool = False

    def __post_init__(self) -> None:
        if (self.kind is TagSemanticKind.RESTRICTION) != (self.restriction is not None):
            msg = f"Official tag {self.key!r} must have a restriction type exactly when it is a restriction."
            raise ConfigurationError(msg)

    @property
    def normalized_name(self) -> str:
        return " ".join(self.name.casefold().split())

    @property
    def label(self) -> str:
        """The name in the reader's language. Only for display, since builds store the English name."""
        return _translated(self.name, self.translations)

    @property
    def explanation(self) -> str | None:
        """The description in the reader's language."""
        return None if self.description is None else _translated(self.description, self.translated_descriptions)

    def conflict(self, patterns: set[str], *, skydoor: bool) -> str | None:
        """Name the placement or pattern that rules out this restriction."""
        if skydoor and self.key in {"semi_flush", "semi_deluxe", "semi_floor_hipster", "semi_ceiling_hipster"}:
            return "Skydoor"
        for key in self.incompatible:
            if key in patterns:
                return key.replace("_", " ").title()
        return None

    def implied(self, kind: str | None) -> tuple[str, ...]:
        """Keys this tag directly implies on builds of `kind`, or on every kind when None."""
        return tuple(
            each if isinstance(each, str) else each.key
            for each in self.implies
            if isinstance(each, str) or kind in each.kinds
        )

    def has_records(self, kind: str) -> bool:
        return self.record_kinds is None or kind in self.record_kinds

    def blocks_decide(self, kind: str) -> bool:
        """Whether the schematic of a build of this kind can decide the tag."""
        if self.archived or self.blocks is None or kind not in self.applies_to:
            return False
        return self.block_kinds is None or kind in self.block_kinds

    def has(self, trait: Trait) -> bool:
        return trait in self.traits


class OfficialTags:
    """The full set of official tags, checked for consistency when built."""

    def __init__(self, tags: Iterable[OfficialTag]) -> None:
        self._tags: dict[str, OfficialTag] = {}
        for tag in tags:
            if tag.key in self._tags:
                msg = f"Duplicate official tag key {tag.key!r}."
                raise ConfigurationError(msg)
            self._tags[tag.key] = tag
        self._expansions: dict[Expansion, str] = {}
        names: dict[str, str] = {}
        for tag in self._tags.values():
            implied = (each if isinstance(each, str) else each.key for each in tag.implies)
            for target in (*implied, *tag.incompatible):
                if target not in self._tags:
                    msg = f"Official tag {tag.key!r} relates to unknown tag {target!r}."
                    raise ConfigurationError(msg)
            if tag.archived:
                continue
            if (other := names.setdefault(f"{tag.kind}:{tag.normalized_name}", tag.key)) != tag.key:
                msg = f"Official tags {other!r} and {tag.key!r} share a name."
                raise ConfigurationError(msg)
            if tag.expansion is not None and self._expansions.setdefault(tag.expansion, tag.key) != tag.key:
                msg = f"More than one official tag is {tag.expansion} expansion."
                raise ConfigurationError(msg)
        if missing := set(Expansion) - set(self._expansions):
            msg = f"No official tag declares expansion {sorted(missing)}."
            raise ConfigurationError(msg)
        trapdoors = [tag for tag in self._tags.values() if tag.has(Trait.TRAPDOOR) and not tag.archived]
        if len(trapdoors) != 1:
            msg = "Exactly one current official tag must make a door a trapdoor."
            raise ConfigurationError(msg)
        self.trapdoor = trapdoors[0]
        """The restriction that makes a door a trapdoor."""
        self._implied: dict[tuple[str, str | None], frozenset[str]] = {}

    def __iter__(self) -> Iterator[OfficialTag]:
        return iter(self._tags.values())

    def __len__(self) -> int:
        return len(self._tags)

    def get(self, key: str | None) -> OfficialTag | None:
        return None if key is None else self._tags.get(key)

    def named(self, name: str) -> OfficialTag | None:
        """Find a current tag by name, or else by declared alias, ignoring case, spacing and hyphens."""
        return self._names.get(_name_key(name))

    def label(self, name: str) -> str:
        """Show a stored tag name in the reader's language, leaving community names as they are."""
        tag = self.named(name)
        return tag.label if tag is not None and tag.name == name else name

    @cached_property
    def _names(self) -> dict[str, OfficialTag]:
        names: dict[str, OfficialTag] = {}
        current = [tag for tag in self._tags.values() if not tag.archived]
        for tag in current:
            names.setdefault(_name_key(tag.name), tag)
        for tag in current:
            for alias in tag.aliases:
                names.setdefault(_name_key(alias), tag)
        return names

    def has(self, key: str | None, trait: Trait) -> bool:
        return (tag := self.get(key)) is not None and tag.has(trait)

    def expansion(self, kind: Expansion) -> OfficialTag:
        return self._tags[self._expansions[kind]]

    def implied_keys(self, keys: Iterable[str | None], kind: str | None) -> set[str]:
        """Return every tag that `keys` imply, directly or through others, on builds of `kind`.

        With no kind, return only what they imply on every kind. Chains may pass through tags that
        don't apply to the kind, so callers that add the result to a build check `applies_to`.
        """
        return set[str]().union(*(self._implied_by(key, kind) for key in keys if key in self._tags))

    def _implied_by(self, key: str, kind: str | None) -> frozenset[str]:
        # Generating record categories asks this for every combination of restrictions.
        if (known := self._implied.get((key, kind))) is not None:
            return known
        found: set[str] = set()
        pending = list(self._tags[key].implied(kind))
        while pending:
            if (each := pending.pop()) not in found:
                found.add(each)
                pending.extend(self._tags[each].implied(kind))
        return self._implied.setdefault((key, kind), frozenset(found))

    def without_implied(self, keys: Iterable[str], kind: str) -> set[str]:
        """Leave out tags that another one already implies, as Hidden Sand does Sand."""
        kept = set(keys)
        return kept - self.implied_keys(kept, kind)

    @cached_property
    def expansion_keys(self) -> frozenset[str]:
        """Keys of every expansion tag."""
        return frozenset(self._expansions.values())

    @cached_property
    def revision(self) -> str:
        """Fingerprint of these definitions and the title rules, which the sync stores."""
        return _digest([TITLE_GRAMMAR_REVISION, [asdict(self._tags[key]) for key in sorted(self._tags)]])

    def stored_digest(self, tag: OfficialTag) -> str:
        """Fingerprint of what the database stores about `tag` and the titles of builds with it."""
        kinds = {kind for each in self for link in each.implies if isinstance(link, Implication) for kind in link.kinds}
        implied = {kind or "": sorted(self._implied_by(tag.key, kind)) for kind in (None, *sorted(kinds))}
        return _digest([_without(tag, _UNSTORED_FIELDS), implied])

    def record_digest(self, kind: str) -> str:
        """Fingerprint of what the records of `kind` depend on: how its tags compete and how titles name them."""
        return _digest(
            [
                [_without(tag, _NON_RECORD_FIELDS), sorted(self._implied_by(tag.key, kind)), tag.has_records(kind)]
                for tag in sorted(self, key=lambda tag: tag.key)
                if tag.kind is not TagSemanticKind.SHOWCASE and kind in tag.applies_to
            ]
        )


def _without(tag: OfficialTag, excluded: frozenset[str]) -> dict[str, object]:
    return {name: value for name, value in asdict(tag).items() if name not in excluded}


def _digest(state: object) -> str:
    # Sets are sorted because string hashing, and so set order, differs between processes.
    text = json.dumps(state, default=lambda value: sorted(value) if isinstance(value, frozenset) else str(value))
    return hashlib.sha256(text.encode()).hexdigest()


def _name_key(name: str) -> str:
    return " ".join(name.casefold().replace("-", " ").split())
