"""Turn door and extender facts into consistently ordered catalogue titles.

RulesTitleFormatter groups terms into sections, orders them, and renders a title
and optional subtitle. It also returns the tokens and diagnostics so consumers
can explain unfamiliar or ambiguous terms without dropping them from display.
Build titles and record titles share this grammar; records add their comparison
class, such as Fastest, before the category title.
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, NotRequired, TypedDict

from squid.core.catalogue.domain.title_terms import TITLE_TERMS
from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid_i18n import current_localization


class TitleSection(StrEnum):
    """A semantic section of a catalogue title."""

    CRITERION = "criterion"
    WIRING = "wiring"
    ANIMATED = "animated"
    SIZE = "size"
    TYPE = "type"
    ORIENTATION = "orientation"
    LENGTH = "length"
    FIXED_NOUN = "fixed_noun"
    COMPONENT = "component"
    MISCELLANEOUS = "miscellaneous"


class TitleDiagnosticCode(StrEnum):
    """A stable reason that title input needs moderator attention."""

    UNKNOWN_TERM = "unknown_term"
    DUPLICATE_TERM = "duplicate_term"
    DUPLICATE_ALIAS = "duplicate_alias"
    AMBIGUOUS_TRAPDOOR = "ambiguous_trapdoor"


class TrapdoorPlacement(StrEnum):
    """The explicit placement which replaces a door orientation."""

    FLOOR = "floor"
    CEILING = "ceiling"
    WALL = "wall"


@dataclass(frozen=True, slots=True)
class TitleToken:
    """One displayed term, its title section, and the input it came from.

    `source_value` defaults to `value`; it differs when rendering replaces the
    original text, such as an orientation replaced by a trapdoor placement.
    """

    value: str
    section: TitleSection
    recognized: bool = True
    source_value: str = ""
    tag_id: int | None = None
    translations: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not self.value.strip():
            msg = tr(t"catalogue-title-token-blank = A title token cannot be blank.")
            raise ValidationError(msg)
        if not self.source_value:
            object.__setattr__(self, "source_value", self.value)

    def label(self) -> str:
        if current_localization().locale in (None, "en"):
            return self.value
        if self.tag_id is not None:
            return dict(self.translations).get(current_localization().locale or "en", self.value)
        # The record vocabulary imports the catalogue grammar during package initialization.
        from squid.core.vocabulary import RECORD_CRITERIA, SEARCH_BUILD_KINDS

        key = _key(self.value)
        if self.section is TitleSection.CRITERION:
            for criterion, label in RECORD_CRITERIA.items():
                if _key(criterion_term(criterion)) == key:
                    return label.resolve()
        if self.section in {TitleSection.FIXED_NOUN, TitleSection.ORIENTATION}:
            kind = "extender" if key == "piston extender" else key
            if kind in SEARCH_BUILD_KINDS:
                return SEARCH_BUILD_KINDS[kind].resolve()
        if self.section is TitleSection.WIRING and (match := re.fullmatch(r"(\d+) (wide|high)", key)):
            number = match[1]
            if match[2] == "wide":
                return tr(t"catalogue-title-wide = {number} wide").resolve()
            return tr(t"catalogue-title-high = {number} high").resolve()
        label = TITLE_TERMS.get(self.section, {}).get(key)
        return self.value if label is None else label.resolve()


@dataclass(frozen=True, slots=True)
class TitleDiagnostic:
    """Structured moderator guidance emitted without rejecting a title."""

    code: TitleDiagnosticCode
    section: TitleSection
    terms: tuple[str, ...]
    message: str

    def as_dict(self) -> dict[str, str | list[str]]:
        """Return the stable JSON representation used by persistence."""
        return {
            "code": self.code.value,
            "section": self.section.value,
            "terms": list(self.terms),
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class FormalHeading:
    first_line: str
    second_line: str | None


@dataclass(frozen=True, slots=True)
class CatalogueName:
    """The formal rules heading and the conventional single-line wording."""

    formal: FormalHeading
    inline: str

    def without_criterion(self, criterion: str) -> CatalogueName:
        """Drop a record name's leading criterion term, leaving its category's name."""
        term = criterion_term(criterion) + " "
        return CatalogueName(
            FormalHeading(self.formal.first_line.removeprefix(term), self.formal.second_line),
            self.inline.removeprefix(term),
        )


def criterion_term(criterion: str) -> str:
    """The term a record's criterion puts before its category's title, such as `Fastest Smallest`."""
    return "Speed-Size Frontier" if criterion == "frontier" else criterion.replace("_", " ").title()


_TAG_SECTIONS = {
    "pattern": TitleSection.TYPE,
    "wiring-placement": TitleSection.WIRING,
    "animated": TitleSection.ANIMATED,
    "component": TitleSection.COMPONENT,
    "miscellaneous": TitleSection.MISCELLANEOUS,
}


@dataclass(frozen=True, slots=True)
class TitleTag:
    """A tag's wording and precedence within a title section."""

    role: str
    name: str
    id: int
    rank: int | None = None
    translations: tuple[tuple[str, str], ...] = ()


class StoredTitleTerm(TypedDict):
    tag_id: NotRequired[int]
    translations: NotRequired[dict[str, str]]
    section: str
    value: str


@dataclass(frozen=True, slots=True)
class FormattedTitle:
    """The classified terms, formal wording and diagnostics of a formatted category."""

    title_tokens: tuple[TitleToken, ...]
    subtitle_tokens: tuple[TitleToken, ...]
    diagnostics: tuple[TitleDiagnostic, ...] = ()

    def parts(self) -> list[StoredTitleTerm]:
        parts: list[StoredTitleTerm] = []
        for token in (*self.title_tokens, *self.subtitle_tokens):
            part: StoredTitleTerm = {"section": token.section.value, "value": token.value}
            if token.tag_id is not None:
                part.update(tag_id=token.tag_id, translations=dict(token.translations))
            parts.append(part)
        return parts

    @classmethod
    def from_parts(cls, parts: list[StoredTitleTerm]) -> FormattedTitle:
        heading = []
        subtitle = []
        for part in parts:
            section = TitleSection(part["section"])
            tokens = subtitle if section in {TitleSection.COMPONENT, TitleSection.MISCELLANEOUS} else heading
            tokens.append(
                TitleToken(
                    part["value"],
                    section,
                    tag_id=part.get("tag_id"),
                    translations=tuple(part.get("translations", {}).items()),
                )
            )
        return cls(tuple(heading), tuple(subtitle))

    def render(self, *, opposite: str = "", omit_criterion: bool = False) -> CatalogueName:
        """Render the classified terms for the current reader."""
        if current_localization().locale in (None, "en"):
            return self._english_name(opposite=opposite, omit_criterion=omit_criterion)
        sections: dict[TitleSection, str] = {}
        for token in (*self.title_tokens, *self.subtitle_tokens):
            if omit_criterion and token.section is TitleSection.CRITERION:
                continue
            right = token.label()
            left = sections.get(token.section)
            sections[token.section] = tr(t"catalogue-title-join = {left} {right}").resolve() if left else right

        criterion = sections.get(TitleSection.CRITERION, "")
        wiring = sections.get(TitleSection.WIRING, "")
        animated = sections.get(TitleSection.ANIMATED, "")
        size = sections.get(TitleSection.SIZE, "")
        length = sections.get(TitleSection.LENGTH, "")
        pattern = sections.get(TitleSection.TYPE, "")
        orientation = sections.get(TitleSection.ORIENTATION, "")
        noun = sections.get(TitleSection.FIXED_NOUN, "")
        orientation_prefix = orientation if noun else ""
        noun = noun or orientation
        category = (
            tr(t"catalogue-title-formal = {wiring} {animated} {size} {orientation_prefix} {length} {pattern} {noun}")
            .resolve()
            .strip()
        )
        components = sections.get(TitleSection.COMPONENT, "")
        misc = sections.get(TitleSection.MISCELLANEOUS, "")
        notes = tr(t"catalogue-title-notes = ({misc})").resolve() if misc else ""
        opposite = TitleToken(opposite, TitleSection.WIRING).label() if opposite else ""

        def line(components: str, notes: str) -> str:
            value = tr(t"catalogue-title-inline = {criterion} {opposite} {components} {category} {notes}").resolve()
            return value.strip()

        second = (
            tr(t"catalogue-title-subtitle = {components} {misc}").resolve()
            if components and misc
            else components or misc
        )
        return CatalogueName(FormalHeading(line("", ""), second or None), line(components, notes))

    def without_restriction(self, labels: set[str], *, tag_id: int | None = None) -> FormattedTitle:
        sections = {TitleSection.WIRING, TitleSection.ANIMATED, TitleSection.COMPONENT, TitleSection.MISCELLANEOUS}

        def keep(token: TitleToken) -> bool:
            if token.section not in sections:
                return True
            if tag_id is not None and token.tag_id is not None:
                return token.tag_id != tag_id
            return token.value.casefold() not in labels

        return FormattedTitle(
            tuple(filter(keep, self.title_tokens)), tuple(filter(keep, self.subtitle_tokens)), self.diagnostics
        )

    @property
    def catalogue_name(self) -> CatalogueName:
        """English wording stored in record definitions and search projections."""
        return self._english_name()

    def _english_name(self, *, opposite: str = "", omit_criterion: bool = False) -> CatalogueName:
        components = [term.value for term in self.subtitle_tokens if term.section is TitleSection.COMPONENT]
        miscellaneous = [term.value for term in self.subtitle_tokens if term.section is TitleSection.MISCELLANEOUS]
        criterion = [term.value for term in self.title_tokens if term.section is TitleSection.CRITERION]
        category = [term.value for term in self.title_tokens if term.section is not TitleSection.CRITERION]
        prefix = ([] if omit_criterion else criterion) + ([opposite] if opposite else [])
        words = [*prefix, *components, *category]
        if miscellaneous:
            words.append(f"({' '.join(miscellaneous)})")
        formal = FormalHeading(" ".join([*prefix, *category]), _render(self.subtitle_tokens) or None)
        return CatalogueName(formal, " ".join(words))


@dataclass(frozen=True, slots=True)
class DoorCategory:
    """Facts used by the piston-door title grammar."""

    wiring_restrictions: tuple[str, ...]
    animated_restrictions: tuple[str, ...]
    size: str
    types: tuple[str, ...]
    orientation: str
    component_restrictions: tuple[str, ...] = ()
    miscellaneous_restrictions: tuple[str, ...] = ()
    trapdoor_placement: TrapdoorPlacement | None = None
    tags: tuple[TitleTag, ...] = ()


@dataclass(frozen=True, slots=True)
class ExtenderCategory:
    """Facts used by the piston-extender title grammar."""

    wiring_restrictions: tuple[str, ...]
    orientation: str
    length: int | None
    types: tuple[str, ...]
    component_restrictions: tuple[str, ...] = ()
    miscellaneous_restrictions: tuple[str, ...] = ()
    tags: tuple[TitleTag, ...] = ()

    def __post_init__(self) -> None:
        if self.length is not None and self.length <= 0:
            msg = tr(t"catalogue-piston-extender-length = Piston extender length must be positive.")
            raise ValidationError(msg)


_ORIENTATIONS = {"skydoor", "door", "trapdoor", "upward", "downward", "horizontal"}
_ALIASES: Final = {"vault": "dual funnel"}


class RulesTitleFormatter:
    """Order door and extender title terms according to the catalogue rules.

    Within each section, ranked tags come first. Ties and unranked terms sort
    alphabetically. Unresolved terms remain visible and produce diagnostics. Duplicate
    terms within a section are rendered once; comparisons ignore case, repeated
    whitespace, and hyphens.

    Component and miscellaneous restrictions appear in the subtitle. Input
    spelling is otherwise preserved rather than converted to a canonical label.
    """

    def format_door(self, category: DoorCategory) -> FormattedTitle:
        """Format wiring, animation, size, type, and orientation in that order.

        An explicit trapdoor placement replaces the orientation and removes
        trapdoor wiring terms. Without a placement, those terms remain and add
        an ambiguity diagnostic. The type `regular` is omitted.
        """
        diagnostics: list[TitleDiagnostic] = []
        wiring = self._terms(category.wiring_restrictions, TitleSection.WIRING, category.tags, diagnostics)
        animated = self._terms(
            category.animated_restrictions,
            TitleSection.ANIMATED,
            category.tags,
            diagnostics,
        )
        types = self._terms(category.types, TitleSection.TYPE, category.tags, diagnostics, omit={"regular"})
        orientation = self._orientation(category, wiring, diagnostics)
        if category.trapdoor_placement is not None:
            wiring = tuple(token for token in wiring if "trapdoor" not in _key(token.source_value))
        title_tokens = (
            *wiring,
            *animated,
            _fixed_token(category.size, TitleSection.SIZE),
            *types,
            orientation,
        )
        subtitle_tokens = self._subtitle(
            category.component_restrictions, category.miscellaneous_restrictions, category.tags, diagnostics
        )
        return FormattedTitle(title_tokens, subtitle_tokens, tuple(diagnostics))

    def format_extender(self, category: ExtenderCategory) -> FormattedTitle:
        """Format wiring, orientation, length, and type before `Piston Extender`."""
        diagnostics: list[TitleDiagnostic] = []
        wiring = self._terms(category.wiring_restrictions, TitleSection.WIRING, category.tags, diagnostics)
        types = self._terms(category.types, TitleSection.TYPE, category.tags, diagnostics, omit={"regular"})
        orientation = self._terms((category.orientation,), TitleSection.ORIENTATION, (), diagnostics)
        title_tokens = (
            *wiring,
            *orientation,
            _fixed_token(str(category.length) if category.length is not None else "?", TitleSection.LENGTH),
            *types,
            _fixed_token("Piston Extender", TitleSection.FIXED_NOUN),
        )
        subtitle_tokens = self._subtitle(
            category.component_restrictions, category.miscellaneous_restrictions, category.tags, diagnostics
        )
        return FormattedTitle(title_tokens, subtitle_tokens, tuple(diagnostics))

    def format_generic(
        self,
        noun: str,
        *,
        tags: tuple[TitleTag, ...] = (),
        wiring: tuple[str, ...],
        animated: tuple[str, ...],
        patterns: tuple[str, ...],
        components: tuple[str, ...],
        miscellaneous: tuple[str, ...],
    ) -> FormattedTitle:
        """Format a build category without a size or orientation grammar."""
        diagnostics: list[TitleDiagnostic] = []
        tokens = (
            *self._terms(wiring, TitleSection.WIRING, tags, diagnostics),
            *self._terms(animated, TitleSection.ANIMATED, tags, diagnostics),
            *self._terms(patterns, TitleSection.TYPE, tags, diagnostics, omit={"regular"}),
            _fixed_token(noun, TitleSection.FIXED_NOUN),
        )
        return FormattedTitle(tokens, self._subtitle(components, miscellaneous, tags, diagnostics), tuple(diagnostics))

    def format_record(self, criterion: str, category: FormattedTitle) -> FormattedTitle:
        """Prefix the base title while preserving the category's subtitle and diagnostics."""
        record_token = _fixed_token(criterion_term(criterion), TitleSection.CRITERION)
        return FormattedTitle((record_token, *category.title_tokens), category.subtitle_tokens, category.diagnostics)

    def _subtitle(
        self,
        components: tuple[str, ...],
        miscellaneous: tuple[str, ...],
        tags: tuple[TitleTag, ...],
        diagnostics: list[TitleDiagnostic],
    ) -> tuple[TitleToken, ...]:
        component_tokens = self._terms(components, TitleSection.COMPONENT, tags, diagnostics)
        miscellaneous_tokens = self._terms(
            miscellaneous,
            TitleSection.MISCELLANEOUS,
            tags,
            diagnostics,
        )
        return (*component_tokens, *miscellaneous_tokens)

    def _orientation(
        self,
        category: DoorCategory,
        wiring: tuple[TitleToken, ...],
        diagnostics: list[TitleDiagnostic],
    ) -> TitleToken:
        trapdoor_terms = tuple(token.source_value for token in wiring if "trapdoor" in _key(token.source_value))
        if category.trapdoor_placement is not None:
            replacement = f"{category.trapdoor_placement.value.title()} Trapdoor"
            return TitleToken(
                value=replacement,
                section=TitleSection.ORIENTATION,
                source_value=category.orientation,
            )
        if trapdoor_terms:
            diagnostics.append(
                TitleDiagnostic(
                    code=TitleDiagnosticCode.AMBIGUOUS_TRAPDOOR,
                    section=TitleSection.ORIENTATION,
                    terms=trapdoor_terms,
                    message="Trapdoor placement is required to replace the door orientation.",
                )
            )
        tokens = self._terms((category.orientation,), TitleSection.ORIENTATION, (), diagnostics)
        return tokens[0]

    def _terms(
        self,
        values: tuple[str, ...],
        section: TitleSection,
        tags: tuple[TitleTag, ...],
        diagnostics: list[TitleDiagnostic],
        *,
        omit: set[str] | None = None,
    ) -> tuple[TitleToken, ...]:
        omitted = omit or set()
        by_name = {_key(tag.name): tag for tag in tags if _TAG_SECTIONS.get(tag.role) is section}
        unique: dict[str, str] = {}
        for raw_value in values:
            value = raw_value.strip()
            if not value:
                continue
            key = _key(value)
            if key in omitted:
                continue
            if key in unique:
                diagnostics.append(
                    TitleDiagnostic(
                        code=TitleDiagnosticCode.DUPLICATE_TERM,
                        section=section,
                        terms=(unique[key], value),
                        message="Duplicate terms are rendered once.",
                    )
                )
                continue
            unique[key] = value

        # Keep a lone alias as written. When both `vault` and `dual funnel` occur,
        # retain the canonical term and report the duplicate to the moderator.
        alias_groups: dict[str, list[str]] = {}
        for key in unique:
            alias_groups.setdefault(_ALIASES.get(key, key), []).append(key)
        for canonical, keys in alias_groups.items():
            if len(keys) < 2:
                continue
            retained = canonical if canonical in keys else keys[0]
            removed = tuple(key for key in keys if key != retained)
            diagnostics.append(
                TitleDiagnostic(
                    code=TitleDiagnosticCode.DUPLICATE_ALIAS,
                    section=section,
                    terms=tuple(unique[key] for key in keys),
                    message=f"Aliases duplicate {unique[retained]!r}; the non-alias term is retained.",
                )
            )
            for key in removed:
                del unique[key]

        def sort_key(key: str) -> tuple[bool, int, str]:
            tag = by_name.get(key)
            rank = tag.rank if tag else None
            return rank is None, rank or 0, key

        tokens = []
        for key in sorted(unique, key=sort_key):
            value = unique[key]
            tag = by_name.get(key)
            recognized = (
                tag is not None
                or _is_dynamic_known(key, section)
                or (section is TitleSection.ORIENTATION and key in _ORIENTATIONS)
            )
            if not recognized:
                diagnostics.append(
                    TitleDiagnostic(
                        code=TitleDiagnosticCode.UNKNOWN_TERM,
                        section=section,
                        terms=(value,),
                        message="The term is retained but has no matching catalogue tag.",
                    )
                )
            tokens.append(
                TitleToken(
                    value,
                    section,
                    recognized=recognized,
                    tag_id=tag.id if tag else None,
                    translations=tag.translations if tag else (),
                )
            )
        return tuple(tokens)


def _key(value: str) -> str:
    return " ".join(value.casefold().replace("-", " ").split())


def _is_dynamic_known(value: str, section: TitleSection) -> bool:
    return section is TitleSection.WIRING and re.fullmatch(r"\d+ (?:wide|high)", value) is not None


def _fixed_token(value: str, section: TitleSection) -> TitleToken:
    return TitleToken(value=value.strip(), section=section)


def _render(tokens: tuple[TitleToken, ...]) -> str:
    return " ".join(token.value for token in tokens)
