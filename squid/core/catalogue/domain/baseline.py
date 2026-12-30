"""Viewer-specific wording for catalogue headings."""

import re
from collections.abc import Collection, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cached_property

from squid.core.catalogue.domain.titles import (
    CatalogueName,
    FormalHeading,
    FormattedTitle,
    TitleToken,
    included_label,
)


@dataclass(frozen=True, slots=True)
class ExpectedRestriction:
    id: int
    name: str
    opposite: str
    """What builds without the restriction may have, as titles write it after `incl.`"""
    aliases: tuple[str, ...]
    kinds: tuple[str, ...]

    def applies(self, kind: str) -> bool:
        return any(item.casefold() == kind.casefold() for item in self.kinds)

    @staticmethod
    def default_opposite(name: str) -> str:
        """What a build without the restriction `name` may have, such as `Observers` for `No Observers`."""
        negated = re.fullmatch(r"(?:not|no) (.+)", name, re.I)
        return negated[1] if negated else f"Non-{name}"

    def omit(self, name: CatalogueName) -> CatalogueName:
        """Drop the restriction from a stored heading whose terms can no longer be told apart."""
        labels = sorted((self.name, *self.aliases), key=len, reverse=True)
        term = re.compile(r"(?<![^\s(])(?:" + "|".join(map(re.escape, labels)) + r")(?:,|(?![^\s)]))", re.I)

        def omit(line: str) -> str:
            stripped = re.sub(r",\s*(?=\)|$)", "", term.sub("", line, count=1))
            stripped = re.sub(r"\(\s*\)", "", stripped)
            return " ".join(stripped.replace("( ", "(").replace(" )", ")").split())

        return CatalogueName(
            FormalHeading(omit(name.formal.first_line), omit(name.formal.second_line or "") or None),
            omit(name.inline),
            name.opening,
        )


@dataclass(frozen=True, slots=True)
class TitleBaseline:
    restrictions: tuple[ExpectedRestriction, ...]

    def render(
        self,
        title: FormattedTitle | CatalogueName,
        *,
        kind: str,
        ids: Collection[int] = (),
        labels: Collection[str] = (),
        record_category: bool = False,
        omit_criterion: bool = False,
    ) -> CatalogueName:
        """Word a title for a reader who takes these restrictions for granted.

        A category lists its restrictions exhaustively, so one that lacks an assumed restriction
        says what it lets in: `2x2 Door (incl. Locational)`. A build may only be missing the tag,
        so its title says nothing.
        """
        missing: list[ExpectedRestriction] = []
        omit_ids: set[int] = set()
        omit_labels: set[str] = set()
        for option in self.restrictions:
            if not option.applies(kind):
                continue
            names = {name.casefold() for name in (option.name, *option.aliases)}
            if (
                (isinstance(title, FormattedTitle) and not record_category)
                or option.id in ids
                or any(label.casefold() in names for label in labels)
            ):
                if isinstance(title, FormattedTitle):
                    omit_ids.add(option.id)
                    omit_labels.update(names)
                else:
                    title = option.omit(title)
            elif record_category:
                missing.append(option)
        if isinstance(title, FormattedTitle):
            if omit_ids:
                title = title.without_restrictions(omit_ids, omit_labels)
            stated = [token.value for token in (*title.title_tokens, *title.subtitle_tokens)]
            return title.render(included=_included(missing, stated), omit_criterion=omit_criterion)
        return title.including(_included(missing, [title.inline]))

    def restriction_labels(self, terms: Sequence[TitleToken], *, kind: str, ids: Collection[int]) -> tuple[str, ...]:
        """Word a record category's restriction `terms` as `render` words its title.

        Restrictions this baseline assumes go unsaid. What the category lets in without them comes last.
        """
        options = [option for option in self.restrictions if option.applies(kind)]
        assumed = {option.id for option in options}
        shown = [term for term in terms if term.tag_id not in assumed]
        included = _included([option for option in options if option.id not in ids], [term.value for term in shown])
        labels = tuple(term.label() for term in shown)
        return (*labels, included_label(included)) if included else labels


def _included(missing: Sequence[ExpectedRestriction], stated: Sequence[str]) -> tuple[str, ...]:
    """What a category without the `missing` restrictions lets in, unless its `stated` terms cover it.

    `Locational With Fixes` already says how far a category goes, and so does `Only Wiring Slime Blocks`.
    """
    return tuple(
        option.opposite
        for option in missing
        if not any(option.opposite.casefold() in term.casefold() for term in stated)
    )


@dataclass(frozen=True)
class BaselinePreferences:
    options: tuple[ExpectedRestriction, ...]
    selection: tuple[int, ...] | None
    default: tuple[int, ...]

    @property
    def effective(self) -> TitleBaseline | None:
        return self.resolve(self.selection)

    @cached_property
    def _by_id(self) -> dict[int, tuple[int, ExpectedRestriction]]:
        return {option.id: (rank, option) for rank, option in enumerate(self.options)}

    def resolve(self, selection: tuple[int, ...] | None) -> TitleBaseline | None:
        ids = set(self.default if selection is None else selection)
        restrictions = tuple(option for _, option in sorted(self._by_id[id_] for id_ in ids if id_ in self._by_id))
        return TitleBaseline(restrictions) if restrictions else None


def baseline_search_option() -> ExpectedRestriction | None:
    """The existing search hint describes a single implied restriction."""
    baseline = display_baseline.get()
    return baseline.restrictions[0] if baseline and len(baseline.restrictions) == 1 else None


display_baseline: ContextVar[TitleBaseline | None] = ContextVar("display_baseline", default=None)
