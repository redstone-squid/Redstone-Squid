"""Turn door and extender facts into consistently ordered catalogue titles.

RulesTitleFormatter groups terms into sections, orders them, and renders a title
and optional subtitle. It also returns the tokens and diagnostics so consumers
can explain unfamiliar or ambiguous terms without dropping them from display.
Build titles and record titles share this grammar; records add their comparison
class, such as Fastest, before the category title.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Final, NotRequired, TypedDict

from squid.core.catalogue.domain.title_terms import TITLE_TERMS
from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid.core.tags.domain.official import Expansion, Trait
from squid.core.tags.official import OFFICIAL_TAGS
from squid_i18n import Text, current_localization


class TitleSection(StrEnum):
    """A semantic section of a catalogue title."""

    CRITERION = "criterion"
    EDITION = "edition"
    WIRING = "wiring"
    ANIMATED = "animated"
    SIZE = "size"
    EXPANSION = "expansion"
    ELIGIBILITY = "eligibility"
    TYPE = "type"
    ORIENTATION = "orientation"
    LENGTH = "length"
    FIXED_NOUN = "fixed_noun"
    COMPONENT = "component"
    MISCELLANEOUS = "miscellaneous"


@dataclass(frozen=True, slots=True)
class OpeningConfiguration:
    """One configuration's opening as the submitter's formula, such as `(2n+1) x 3`."""

    formula: str
    label: str | None = None
    condition: str | None = None
    """When the formula applies, such as `n mod 2 = 0`."""


@dataclass(frozen=True, slots=True)
class ComplexOpening:
    """An expandable opening that a title is too short to state.

    Titles leave the size out, so screens show this beside or under them.
    """

    term: str
    """The title's word for the expansion, such as `Expandable`, in the reader's language."""
    configurations: tuple[OpeningConfiguration, ...]
    """Empty when the submitter only described the opening in words."""

    def summary(self) -> Text:
        """The formula if it is short, otherwise only how many there are or that it is complex."""
        match self.configurations:
            case (OpeningConfiguration(formula=formula),) if len(formula) <= 40:
                return Text(formula)
            case (_, _, *_):
                count = len(self.configurations)
                return tr(t"catalogue-opening-configurations = {count} configurations")
            case _:
                return tr(t"catalogue-opening-complex = complex size")


class TitleDiagnosticCode(StrEnum):
    """A stable reason that title input needs moderator attention."""

    UNKNOWN_TERM = "unknown_term"
    DUPLICATE_TERM = "duplicate_term"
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
    The tag fields are set when the term came from a tag; storage keeps only
    the ID and translations.
    """

    value: str
    section: TitleSection
    recognized: bool = True
    source_value: str = ""
    tag_id: int | None = None
    translations: tuple[tuple[str, str], ...] = ()
    tag_key: str | None = None
    opening: tuple[OpeningConfiguration, ...] | None = None
    """On an expansion term, the opening's formulas when the title cannot state its size."""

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
        if self.section in {TitleSection.WIRING, TitleSection.SIZE} and (
            match := re.fullmatch(r"(\d+) (wide|high)", key)
        ):
            number = match[1]
            if match[2] == "wide":
                return tr(t"catalogue-title-wide = {number} wide").resolve()
            return tr(t"catalogue-title-high = {number} high").resolve()
        if self.section is TitleSection.MISCELLANEOUS and (
            match := re.fullmatch(r"([a-zA-Z]\w{0,3}) even", self.value)
        ):
            parameter = match[1]
            return tr(t"catalogue-title-even = {parameter} even").resolve()
        # Orientation and size words are grammar, even where a tag alias spells the same word.
        if self.section not in {TitleSection.ORIENTATION, TitleSection.SIZE} and (
            tag := OFFICIAL_TAGS.named(self.value)
        ):
            return dict(tag.translations).get(current_localization().locale or "en", self.value)
        section = (
            TitleSection.WIRING if self.section in {TitleSection.EXPANSION, TitleSection.ELIGIBILITY} else self.section
        )
        label = TITLE_TERMS.get(section, {}).get(key)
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
    opening: ComplexOpening | None = None
    """The opening of a door whose title leaves out its size."""

    @property
    def reference(self) -> str:
        """The one-line name with any complex opening, for plain text that has no room for a second line."""
        return self.inline if self.opening is None else f"{self.inline}, {self.opening.summary().resolve()}"

    def without_criterion(self, criterion: str) -> CatalogueName:
        """Drop a record name's leading criterion term, leaving its category's name."""
        term = criterion_term(criterion) + " "
        return CatalogueName(
            FormalHeading(self.formal.first_line.removeprefix(term), self.formal.second_line),
            self.inline.removeprefix(term),
            self.opening,
        )

    def including(self, terms: Sequence[str]) -> CatalogueName:
        """Add what a category lets in to the qualifiers of an English name."""
        if not terms:
            return self
        note = _included_text(terms)
        second = self.formal.second_line
        return CatalogueName(
            FormalHeading(self.formal.first_line, f"{second}, {note}" if second else note),
            f"{self.inline[:-1]}, {note})" if self.inline.endswith(")") else f"{self.inline} ({note})",
            self.opening,
        )

    def distinct(self, given_name: str | None) -> str | None:
        """Return a creator's name for the build, or None when it only repeats words of this name.

        A name such as "3x3 Piston Door" under the title "3x3 Flush Piston Door" tells readers
        nothing new, so screens that lead with the given name fall back to the catalogue name.
        """
        if given_name is None or not (given_name := " ".join(given_name.split())):
            return None
        words = set(re.findall(r"\w+", f"{self.inline} {self.formal.first_line}".casefold()))
        return None if set(re.findall(r"\w+", given_name.casefold())) <= words else given_name


def _included_text(terms: Sequence[str]) -> str:
    return f"incl. {', '.join(terms)}"


def included_label(terms: Sequence[str]) -> str:
    """Say in the reader's language that a category also lets in `terms`."""
    if current_localization().locale in (None, "en"):
        return _included_text(terms)
    listed = _listed(TitleToken(term, TitleSection.MISCELLANEOUS).label() for term in terms)
    return tr(t"catalogue-title-included = incl. {listed}").resolve()


def _listed(labels: Iterable[str]) -> str:
    value = ""
    for label in labels:
        left, right = value, label
        value = tr(t"catalogue-title-list-join = {left}, {right}").resolve() if left else right
    return value


def criterion_term(criterion: str) -> str:
    """The term a record's criterion puts before its category's title, such as `Fastest Smallest`."""
    return "Speed-Size Frontier" if criterion == "frontier" else criterion.replace("_", " ").title()


@dataclass(frozen=True, slots=True)
class TitleTag:
    """A tag as a title term: its wording, identity, and precedence within its section."""

    name: str
    id: int
    key: str
    rank: int | None = None
    translations: tuple[tuple[str, str], ...] = ()


type TitleTerm = TitleTag | str
"""A resolved tag, or a name that matched no tag and is shown as written."""


class StoredOpening(TypedDict):
    formula: str
    label: str | None
    condition: str | None


class StoredTitleTerm(TypedDict):
    tag_id: NotRequired[int]
    translations: NotRequired[dict[str, str]]
    section: str
    value: str
    opening: NotRequired[list[StoredOpening]]


_SUBTITLE_SECTIONS = {TitleSection.COMPONENT, TitleSection.MISCELLANEOUS, TitleSection.ELIGIBILITY}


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
            if token.opening is not None:
                part["opening"] = [
                    {"formula": item.formula, "label": item.label, "condition": item.condition}
                    for item in token.opening
                ]
            parts.append(part)
        return parts

    @classmethod
    def from_parts(cls, parts: list[StoredTitleTerm]) -> FormattedTitle:
        heading = []
        subtitle = []
        for part in parts:
            section = TitleSection(part["section"])
            tokens = subtitle if section in _SUBTITLE_SECTIONS else heading
            tokens.append(
                TitleToken(
                    part["value"],
                    section,
                    tag_id=part.get("tag_id"),
                    translations=tuple(part.get("translations", {}).items()),
                    opening=tuple(OpeningConfiguration(**item) for item in part["opening"])
                    if "opening" in part
                    else None,
                )
            )
        return cls(tuple(heading), tuple(subtitle))

    def render(self, *, included: tuple[str, ...] = (), omit_criterion: bool = False) -> CatalogueName:
        """Render the classified terms for the current reader, then what the category lets in as `included`."""
        if current_localization().locale in (None, "en"):
            return self._english_name(omit_criterion=omit_criterion).including(included)
        sections: dict[TitleSection, str] = {}
        components, qualifiers = self._subtitle_groups()
        for token in (*self.title_tokens, *components):
            if omit_criterion and token.section is TitleSection.CRITERION:
                continue
            right = token.label()
            left = sections.get(token.section)
            sections[token.section] = tr(t"catalogue-title-join = {left} {right}").resolve() if left else right

        criterion = sections.get(TitleSection.CRITERION, "")
        edition = sections.get(TitleSection.EDITION, "")
        wiring = sections.get(TitleSection.WIRING, "")
        animated = sections.get(TitleSection.ANIMATED, "")
        size = sections.get(TitleSection.SIZE, "")
        expansion = sections.get(TitleSection.EXPANSION, "")
        length = sections.get(TitleSection.LENGTH, "")
        pattern = sections.get(TitleSection.TYPE, "")
        orientation = sections.get(TitleSection.ORIENTATION, "")
        noun = sections.get(TitleSection.FIXED_NOUN, "")
        orientation_prefix = orientation if noun else ""
        noun = noun or orientation
        category = (
            tr(
                t"catalogue-title-formal = {wiring} {animated} {size} {expansion} {orientation_prefix} {length} {pattern} {noun}"
            )
            .resolve()
            .strip()
        )

        def line(components: str, notes: str) -> str:
            value = tr(t"catalogue-title-line = {criterion} {edition} {components} {category} {notes}").resolve()
            return value.strip()

        qualifier_labels = [token.label() for token in qualifiers]
        if included:
            qualifier_labels.append(included_label(included))
        misc = _listed(qualifier_labels)
        notes = tr(t"catalogue-title-notes = ({misc})").resolve() if misc else ""
        return CatalogueName(
            FormalHeading(line("", ""), _listed((*(token.label() for token in components), *qualifier_labels)) or None),
            line(sections.get(TitleSection.COMPONENT, ""), notes),
            self._opening(),
        )

    def _opening(self) -> ComplexOpening | None:
        for token in self.title_tokens:
            if token.opening is not None:
                return ComplexOpening(token.label(), token.opening)
        return None

    def for_edition(self, edition: str) -> FormattedTitle:
        """Name the edition whose records this category belongs to."""
        return replace(self, title_tokens=(_fixed_token(edition, TitleSection.EDITION), *self.title_tokens))

    def _subtitle_groups(self) -> tuple[tuple[TitleToken, ...], tuple[TitleToken, ...]]:
        """The component terms, then the qualifiers a one-line title puts in parentheses."""

        def of(section: TitleSection) -> tuple[TitleToken, ...]:
            return tuple(token for token in self.subtitle_tokens if token.section is section)

        return of(TitleSection.COMPONENT), (*of(TitleSection.ELIGIBILITY), *of(TitleSection.MISCELLANEOUS))

    def without_restrictions(self, ids: set[int], labels: set[str]) -> FormattedTitle:
        sections = {TitleSection.WIRING, TitleSection.ANIMATED, TitleSection.EXPANSION, *_SUBTITLE_SECTIONS}

        def keep(token: TitleToken) -> bool:
            if token.section not in sections:
                return True
            if token.tag_id is not None:
                return token.tag_id not in ids
            return token.value.casefold() not in labels

        return FormattedTitle(
            tuple(filter(keep, self.title_tokens)), tuple(filter(keep, self.subtitle_tokens)), self.diagnostics
        )

    def restriction_terms(self, ids: set[int], labels: set[str]) -> tuple[TitleToken, ...]:
        """The terms `without_restrictions` drops, in title order."""
        kept = self.without_restrictions(ids, labels)
        kept_tokens = {*kept.title_tokens, *kept.subtitle_tokens}
        return tuple(token for token in (*self.title_tokens, *self.subtitle_tokens) if token not in kept_tokens)

    def without_size(self) -> FormattedTitle:
        """Drop the door opening and extender length, leaving the name its other sizes share."""

        def keep(token: TitleToken) -> bool:
            return token.section not in {TitleSection.SIZE, TitleSection.LENGTH}

        return FormattedTitle(
            tuple(filter(keep, self.title_tokens)), tuple(filter(keep, self.subtitle_tokens)), self.diagnostics
        )

    @property
    def catalogue_name(self) -> CatalogueName:
        """English wording stored in record definitions and search projections."""
        return self._english_name()

    def _english_name(self, *, omit_criterion: bool = False) -> CatalogueName:
        components, qualifiers = self._subtitle_groups()
        criterion = [term.value for term in self.title_tokens if term.section is TitleSection.CRITERION]
        edition = [term.value for term in self.title_tokens if term.section is TitleSection.EDITION]
        category = [
            term.value
            for term in self.title_tokens
            if term.section not in {TitleSection.CRITERION, TitleSection.EDITION}
        ]
        prefix = ([] if omit_criterion else criterion) + edition
        words = [*prefix, *(term.value for term in components), *category]
        if qualifiers:
            words.append(f"({', '.join(term.value for term in qualifiers)})")
        subtitle = ", ".join(term.value for term in (*components, *qualifiers))
        formal = FormalHeading(" ".join([*prefix, *category]), subtitle or None)
        return CatalogueName(formal, " ".join(words), self._opening())


@dataclass(frozen=True, slots=True)
class DoorCategory:
    """Facts used by the piston-door title grammar.

    `expansion` is how far the door expands, which may be inferred rather than assigned.
    `opening` holds its formulas when `size` cannot express them.
    """

    wiring_restrictions: tuple[TitleTerm, ...]
    animated_restrictions: tuple[TitleTerm, ...]
    size: str
    types: tuple[TitleTerm, ...]
    orientation: str
    component_restrictions: tuple[TitleTerm, ...] = ()
    miscellaneous_restrictions: tuple[TitleTerm, ...] = ()
    trapdoor_placement: TrapdoorPlacement | None = None
    expansion: Expansion | None = None
    expansion_note: str | None = None
    opening: tuple[OpeningConfiguration, ...] | None = None
    record_opening: bool = False


@dataclass(frozen=True, slots=True)
class ExtenderCategory:
    """Facts used by the piston-extender title grammar."""

    wiring_restrictions: tuple[TitleTerm, ...]
    orientation: str
    length: int | None
    types: tuple[TitleTerm, ...]
    component_restrictions: tuple[TitleTerm, ...] = ()
    miscellaneous_restrictions: tuple[TitleTerm, ...] = ()

    def __post_init__(self) -> None:
        if self.length is not None and self.length <= 0:
            msg = tr(t"catalogue-piston-extender-length = Piston extender length must be positive.")
            raise ValidationError(msg)


_ORIENTATIONS: Final = {"skydoor", "door", "trapdoor", "upward", "downward", "horizontal"}


class RulesTitleFormatter:
    """Order door and extender title terms according to the catalogue rules.

    Within each section, ranked tags come first. Ties and unranked terms sort
    alphabetically. Unresolved terms remain visible and produce diagnostics. Duplicate
    terms within a section are rendered once; comparisons ignore case, repeated
    whitespace, and hyphens. The Regular pattern is the default and never shown.

    Component and miscellaneous restrictions appear in the subtitle. Input
    spelling is otherwise preserved rather than converted to a canonical label.
    Rules that single out particular tags recognize them by stable key.
    """

    def format_door(self, category: DoorCategory) -> FormattedTitle:
        """Format wiring, animation, size, type, and orientation in that order.

        An explicit trapdoor placement replaces the orientation and removes
        trapdoor wiring terms. Without a placement, those terms remain and add
        an ambiguity diagnostic. A full or semi floor hipster replaces a `Door`
        orientation with `Hipster` or `Semi Hipster`.
        """
        diagnostics: list[TitleDiagnostic] = []
        wiring = self._terms(category.wiring_restrictions, TitleSection.WIRING, diagnostics)
        expansion = ()
        if category.expansion is not None:
            declared = OFFICIAL_TAGS.expansion(category.expansion)
            term = next((token for token in wiring if token.tag_key == declared.key), None)
            expansion = (
                replace(
                    term or _fixed_token(declared.name, TitleSection.EXPANSION),
                    section=TitleSection.EXPANSION,
                    opening=category.opening,
                ),
            )
            wiring = tuple(token for token in wiring if token.tag_key not in OFFICIAL_TAGS.expansion_keys)
        animated = self._terms(category.animated_restrictions, TitleSection.ANIMATED, diagnostics)
        types = self._terms(category.types, TitleSection.TYPE, diagnostics)
        orientation = self._orientation(category, wiring, diagnostics)
        if category.trapdoor_placement is not None:
            wiring = tuple(token for token in wiring if not OFFICIAL_TAGS.has(token.tag_key, Trait.TRAPDOOR))
        replacement = next(
            (
                (token, tag.orientation)
                for token in wiring
                if (tag := OFFICIAL_TAGS.get(token.tag_key)) is not None and tag.orientation is not None
            ),
            None,
        )
        if replacement is not None and _key(orientation.value) in {"door", "door*"}:
            token, word = replacement
            wiring = tuple(item for item in wiring if item is not token)
            orientation = TitleToken(word, TitleSection.ORIENTATION, source_value=token.source_value)
        size = (_fixed_token(category.size, TitleSection.SIZE),) if category.size else ()
        title_tokens = (
            *wiring,
            *animated,
            *size,
            *expansion,
            *types,
            orientation,
        )
        subtitle_tokens = self._subtitle(
            category.component_restrictions, category.miscellaneous_restrictions, diagnostics
        )
        if category.expansion_note:
            # The note qualifies the size, so it comes before the restrictions.
            subtitle_tokens = (_fixed_token(category.expansion_note, TitleSection.MISCELLANEOUS), *subtitle_tokens)
        title = FormattedTitle(title_tokens, subtitle_tokens, tuple(diagnostics))
        return self._door_record_category(title) if category.record_opening else title

    def _door_record_category(self, category: FormattedTitle) -> FormattedTitle:
        """Move expansion eligibility into the qualifiers of a concrete opening."""
        qualifiers = tuple(
            replace(token, section=TitleSection.ELIGIBILITY)
            for token in category.title_tokens
            if token.section is TitleSection.WIRING and token.tag_key in OFFICIAL_TAGS.expansion_keys
        )
        return replace(
            category,
            title_tokens=tuple(
                token
                for token in category.title_tokens
                if token.section is not TitleSection.WIRING or token.tag_key not in OFFICIAL_TAGS.expansion_keys
            ),
            subtitle_tokens=(*qualifiers, *category.subtitle_tokens),
        )

    def format_extender(self, category: ExtenderCategory) -> FormattedTitle:
        """Format wiring, orientation, length, and type before `Piston Extender`."""
        diagnostics: list[TitleDiagnostic] = []
        wiring = self._terms(category.wiring_restrictions, TitleSection.WIRING, diagnostics)
        types = self._terms(category.types, TitleSection.TYPE, diagnostics)
        orientation = self._terms((category.orientation,), TitleSection.ORIENTATION, diagnostics)
        title_tokens = (
            *wiring,
            *orientation,
            _fixed_token(str(category.length) if category.length is not None else "?", TitleSection.LENGTH),
            *types,
            _fixed_token("Piston Extender", TitleSection.FIXED_NOUN),
        )
        subtitle_tokens = self._subtitle(
            category.component_restrictions, category.miscellaneous_restrictions, diagnostics
        )
        return FormattedTitle(title_tokens, subtitle_tokens, tuple(diagnostics))

    def format_generic(
        self,
        noun: str | None,
        *,
        size: str | None = None,
        wiring: tuple[TitleTerm, ...],
        animated: tuple[TitleTerm, ...],
        patterns: tuple[TitleTerm, ...],
        components: tuple[TitleTerm, ...],
        miscellaneous: tuple[TitleTerm, ...],
    ) -> FormattedTitle:
        """For typed entrance and utility records the pattern itself names the category."""
        diagnostics: list[TitleDiagnostic] = []
        tokens = (
            *self._terms(wiring, TitleSection.WIRING, diagnostics),
            *self._terms(animated, TitleSection.ANIMATED, diagnostics),
            *((_fixed_token(size, TitleSection.SIZE),) if size else ()),
            *self._terms(patterns, TitleSection.TYPE, diagnostics),
            *((_fixed_token(noun, TitleSection.FIXED_NOUN),) if noun else ()),
        )
        return FormattedTitle(tokens, self._subtitle(components, miscellaneous, diagnostics), tuple(diagnostics))

    def format_record(self, criterion: str, category: FormattedTitle) -> FormattedTitle:
        """Prefix the base title while preserving the category's subtitle and diagnostics."""
        record_token = _fixed_token(criterion_term(criterion), TitleSection.CRITERION)
        return FormattedTitle((record_token, *category.title_tokens), category.subtitle_tokens, category.diagnostics)

    def _subtitle(
        self,
        components: tuple[TitleTerm, ...],
        miscellaneous: tuple[TitleTerm, ...],
        diagnostics: list[TitleDiagnostic],
    ) -> tuple[TitleToken, ...]:
        return (
            *self._terms(components, TitleSection.COMPONENT, diagnostics),
            *self._terms(miscellaneous, TitleSection.MISCELLANEOUS, diagnostics),
        )

    def _orientation(
        self,
        category: DoorCategory,
        wiring: tuple[TitleToken, ...],
        diagnostics: list[TitleDiagnostic],
    ) -> TitleToken:
        trapdoor_terms = tuple(
            token.source_value for token in wiring if OFFICIAL_TAGS.has(token.tag_key, Trait.TRAPDOOR)
        )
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
        tokens = self._terms((category.orientation,), TitleSection.ORIENTATION, diagnostics)
        return tokens[0]

    def _terms(
        self, terms: tuple[TitleTerm, ...], section: TitleSection, diagnostics: list[TitleDiagnostic]
    ) -> tuple[TitleToken, ...]:
        unique: dict[str, TitleTerm] = {}
        for term in terms:
            if isinstance(term, TitleTag) and OFFICIAL_TAGS.has(term.key, Trait.IMPLICIT):
                continue
            value = (term.name if isinstance(term, TitleTag) else term).strip()
            if not value:
                continue
            key = _key(value)
            if (first := unique.get(key)) is not None:
                diagnostics.append(
                    TitleDiagnostic(
                        code=TitleDiagnosticCode.DUPLICATE_TERM,
                        section=section,
                        terms=((first.name if isinstance(first, TitleTag) else first).strip(), value),
                        message="Duplicate terms are rendered once.",
                    )
                )
                continue
            unique[key] = term

        def sort_key(key: str) -> tuple[bool, int, str]:
            term = unique[key]
            rank = term.rank if isinstance(term, TitleTag) else None
            return rank is None, rank or 0, key

        tokens = []
        for key in sorted(unique, key=sort_key):
            match unique[key]:
                case TitleTag() as tag:
                    tokens.append(
                        TitleToken(
                            tag.name.strip(), section, tag_id=tag.id, translations=tag.translations, tag_key=tag.key
                        )
                    )
                case str() as name:
                    value = name.strip()
                    recognized = _is_dynamic_known(key, section) or (
                        section is TitleSection.ORIENTATION and key in _ORIENTATIONS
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
                    tokens.append(TitleToken(value, section, recognized=recognized))
        return tuple(tokens)


def _key(value: str) -> str:
    return " ".join(value.casefold().replace("-", " ").split())


def _is_dynamic_known(value: str, section: TitleSection) -> bool:
    return section is TitleSection.WIRING and re.fullmatch(r"\d+ (?:wide|high)", value) is not None


def _fixed_token(value: str, section: TitleSection) -> TitleToken:
    return TitleToken(value=value.strip(), section=section)
