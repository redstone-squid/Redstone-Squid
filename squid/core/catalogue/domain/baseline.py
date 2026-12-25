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
    TitleSection,
    TitleToken,
    criterion_term,
)


@dataclass(frozen=True, slots=True)
class BaselineRestriction:
    id: int
    name: str
    opposite: str
    aliases: tuple[str, ...]
    kinds: tuple[str, ...]

    def applies(self, kind: str) -> bool:
        return any(item.casefold() == kind.casefold() for item in self.kinds)

    def display(self, name: CatalogueName, *, present: bool, criterion: str = "") -> CatalogueName:
        """Adapt a stored heading whose restriction terms precede the miscellaneous terms."""
        prefix = criterion_term(criterion)
        if present:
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

        def insert(line: str) -> str:
            if prefix and line.startswith(prefix + " "):
                return f"{prefix} {self.opposite}{line[len(prefix) :]}"
            return f"{self.opposite} {line}"

        return CatalogueName(
            FormalHeading(insert(name.formal.first_line), name.formal.second_line), insert(name.inline), name.opening
        )


@dataclass(frozen=True, slots=True)
class TitleBaseline:
    restrictions: tuple[BaselineRestriction, ...]

    def render(
        self,
        title: FormattedTitle | CatalogueName,
        *,
        kind: str,
        ids: Collection[int] = (),
        labels: Collection[str] = (),
        record_category: bool = False,
        criterion: str = "",
        omit_criterion: bool = False,
    ) -> CatalogueName:
        """A category defines allowed restrictions exhaustively. An untagged build does not."""
        missing: list[BaselineRestriction] = []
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
                    title = option.display(title, present=True, criterion=criterion)
            elif record_category:
                missing.append(option)
        if isinstance(title, FormattedTitle):
            if omit_ids:
                title = title.without_restrictions(omit_ids, omit_labels)
            return title.render(opposites=tuple(item.opposite for item in missing), omit_criterion=omit_criterion)
        name = title
        for option in reversed(missing):
            name = option.display(name, present=False, criterion=criterion)
        return name

    def restriction_labels(self, terms: Sequence[TitleToken], *, kind: str, ids: Collection[int]) -> tuple[str, ...]:
        """Word a record category's restriction `terms` as `render` words its title.

        Restrictions this baseline assumes go unsaid, and those it assumes but the category
        lacks read as their opposite.
        """
        options = [option for option in self.restrictions if option.applies(kind)]
        assumed = {option.id for option in options}
        opposites = [
            TitleToken(option.opposite, TitleSection.WIRING).label() for option in options if option.id not in ids
        ]
        return (*opposites, *(term.label() for term in terms if term.tag_id not in assumed))


@dataclass(frozen=True)
class BaselinePreferences:
    options: tuple[BaselineRestriction, ...]
    selection: tuple[int, ...] | None
    default: tuple[int, ...]

    @property
    def effective(self) -> TitleBaseline | None:
        return self.resolve(self.selection)

    @cached_property
    def _by_id(self) -> dict[int, tuple[int, BaselineRestriction]]:
        return {option.id: (rank, option) for rank, option in enumerate(self.options)}

    def resolve(self, selection: tuple[int, ...] | None) -> TitleBaseline | None:
        ids = set(self.default if selection is None else selection)
        restrictions = tuple(option for _, option in sorted(self._by_id[id_] for id_ in ids if id_ in self._by_id))
        return TitleBaseline(restrictions) if restrictions else None


def baseline_search_option() -> BaselineRestriction | None:
    """The existing search hint describes a single implied restriction."""
    baseline = display_baseline.get()
    return baseline.restrictions[0] if baseline and len(baseline.restrictions) == 1 else None


display_baseline: ContextVar[TitleBaseline | None] = ContextVar("display_baseline", default=None)
