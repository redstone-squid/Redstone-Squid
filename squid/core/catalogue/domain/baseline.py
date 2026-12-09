"""Viewer-specific wording for catalogue headings."""

import re
from contextvars import ContextVar
from dataclasses import dataclass

from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading, FormattedTitle, criterion_term


@dataclass(frozen=True, slots=True)
class BaselineRestriction:
    id: int
    name: str
    opposite: str
    aliases: tuple[str, ...]
    kinds: tuple[str, ...]

    def applies(self, kind: str) -> bool:
        return any(item.casefold() == kind.casefold() for item in self.kinds)

    def render(self, title: FormattedTitle, *, present: bool, omit_criterion: bool = False) -> CatalogueName:
        if present:
            labels = {label.casefold() for label in (self.name, *self.aliases)}
            return title.without_restriction(labels, tag_id=self.id).render(omit_criterion=omit_criterion)
        return title.render(opposite=self.opposite, omit_criterion=omit_criterion)

    def display(self, name: CatalogueName, *, present: bool, criterion: str = "") -> CatalogueName:
        """Adapt a stored heading whose restriction terms precede the miscellaneous terms."""
        prefix = criterion_term(criterion)
        if present:
            labels = sorted((self.name, *self.aliases), key=len, reverse=True)
            term = re.compile(r"(?<![^\s(])(?:" + "|".join(map(re.escape, labels)) + r")(?![^\s)])", re.I)

            def omit(line: str) -> str:
                stripped = re.sub(r"\(\s*\)", "", term.sub("", line, count=1))
                return " ".join(stripped.replace("( ", "(").replace(" )", ")").split())

            return CatalogueName(
                FormalHeading(omit(name.formal.first_line), omit(name.formal.second_line or "") or None),
                omit(name.inline),
            )

        def insert(line: str) -> str:
            if prefix and line.startswith(prefix + " "):
                return f"{prefix} {self.opposite}{line[len(prefix) :]}"
            return f"{self.opposite} {line}"

        return CatalogueName(
            FormalHeading(insert(name.formal.first_line), name.formal.second_line), insert(name.inline)
        )


@dataclass(frozen=True, slots=True)
class BaselinePreferences:
    options: tuple[BaselineRestriction, ...]
    selection: int | None
    default: int

    @property
    def effective(self) -> BaselineRestriction | None:
        return self.resolve(self.selection)

    def resolve(self, selection: int | None) -> BaselineRestriction | None:
        """Fall back to the catalogue default when a saved restriction has retired."""
        if selection == 0:
            return None
        default = None
        for option in self.options:
            if option.id == selection:
                return option
            if option.id == self.default:
                default = option
        return default


display_baseline: ContextVar[BaselineRestriction | None] = ContextVar("display_baseline", default=None)
