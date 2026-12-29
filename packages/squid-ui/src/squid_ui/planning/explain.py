"""Explain why a document does not fit, or why its parts did not get their preferred forms.

Call `explain` while developing a screen. It answers by planning variations of the
document, so it costs many times an ordinary plan, and ordinary plans never run it.

A conflict is found by removing parts for as long as the rest still fails. A form is
explained by forcing the preferred one and comparing the best layout that remains.
"""

import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import batched
from typing import Any, Self, cast, override

from squid_ui import scene
from squid_ui.authoring.adaptations import Wrapper
from squid_ui.authoring.keys import is_automatic
from squid_ui.authoring.presentations import Alternatives, FidelityEffect, Omission, Shortening
from squid_ui.authoring.semantic import (
    ActionRow,
    Actions,
    ComponentPlacement,
    Container,
    Contextual,
    Details,
    Document,
    DocumentLike,
    Fields,
    Group,
    Item,
    Items,
    List,
    Media,
    Table,
)
from squid_ui.content.text import Localization, Text
from squid_ui.errors import LayoutError, LayoutInvariantError, LayoutSearchExhaustedError
from squid_ui.planning.allocation_policy import SearchDiagnostics, dense_ranks
from squid_ui.planning.caches import ExactPlanCache
from squid_ui.planning.composition import (
    CandidateViolation,
    CapacityExceeded,
    ConstraintViolation,
    LocalCapacityExceeded,
    OccurrenceId,
    SemanticOccurrence,
    WorkBudget,
)
from squid_ui.planning.errors import (
    CompositionInfeasibleError,
    CompositionSearchExhaustedError,
    CompositionUnsupportedError,
)
from squid_ui.planning.planner import plan_request, planning_context, prepare_request
from squid_ui.planning.request import AutomaticComposition, FixedComposition, PlanRequest
from squid_ui.planning.result import PlanResult
from squid_ui.planning.rules import lower_rules
from squid_ui.planning.search.offers import OfferExplorer
from squid_ui.planning.semantic_index import FieldPart, ItemBranch, SemanticGraph, TableCell, semantic_graph
from squid_ui.presentation_state import RetainedCompositionUpdate
from squid_ui.target_types import Structure

DEFAULT_EXPLANATION_BUDGET = 5_000_000


@dataclass(frozen=True, slots=True)
class Part:
    """One authored part of the document and a readable name for it."""

    path: tuple[str, ...]
    name: str

    @override
    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True, slots=True)
class Overflow:
    """One limit the parts exceed. `minimum` means every layout uses at least this much."""

    limit: str
    used: int
    capacity: int
    minimum: bool = False

    @override
    def __str__(self) -> str:
        quantity = f"{self.used}, limit {self.capacity}"
        return f"{self.limit}: at least {quantity}" if self.minimum else f"{self.limit}: {quantity} in the closest try"


class Failure(StrEnum):
    INFEASIBLE = "infeasible"
    """Every layout was ruled out."""
    EXHAUSTED = "exhausted"
    """The search stopped before finding a layout; one may exist."""
    UNSUPPORTED = "unsupported"
    """The target cannot draw some of the content."""


@dataclass(frozen=True, slots=True)
class Conflict:
    """Parts that cannot be displayed together."""

    parts: tuple[Part, ...]
    failure: Failure
    overflows: tuple[Overflow, ...] = ()
    reasons: tuple[str, ...] = ()
    """Broken rules other than a capacity, such as a required grouping."""
    unverified: tuple[Part, ...] = ()
    """Parts whose removal could not be shown to make the rest fit."""

    @property
    def minimal(self) -> bool:
        """Whether removing any one of `parts` was shown to make the rest fit."""
        return bool(self.parts) and not self.unverified

    @override
    def __str__(self) -> str:
        verdict = {
            Failure.INFEASIBLE: "cannot fit" + (" together" if len(self.parts) > 1 else ""),
            Failure.EXHAUSTED: "did not fit before the search ran out of work",
            Failure.UNSUPPORTED: "cannot be drawn on this target",
        }[self.failure]
        if len(self.parts) == 1 and self.failure is Failure.INFEASIBLE:
            verdict += " even alone"
        if len(self.parts) > 2:
            lines = [f"These {len(self.parts)} parts {verdict}:", *(f"  - {part}" for part in self.parts)]
        else:
            lines = [f"{' and '.join(map(str, self.parts)) or 'The document'} {verdict}."]
        lines += [f"  {detail}" for detail in (*self.overflows, *self.reasons)]
        if self.unverified:
            lines.append(f"  Not proven minimal; unverified: {', '.join(map(str, self.unverified))}.")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class FormChange:
    """A part that takes another form when a different part gets its preferred one."""

    part: Part
    before: str | None
    after: str | None
    worse: bool

    @override
    def __str__(self) -> str:
        return f"{self.part}: {self.before or 'absent'} → {self.after or 'absent'}"


class FormOutcome(StrEnum):
    BLOCKED = "blocked"
    """No layout has the preferred form."""
    TRADED = "traded"
    """A layout has it, at the expense of something the planner values more."""
    MISSED = "missed"
    """A layout has it and gives up nothing, so the original search stopped too early."""
    UNDECIDED = "undecided"
    """The search ran out of work before finding a layout with it."""


@dataclass(frozen=True, slots=True)
class FormExplanation:
    """Why one part has `chosen` instead of the higher-ranked `preferred`."""

    part: Part
    chosen: str
    preferred: str
    outcome: FormOutcome
    conflict: Conflict | None = None
    changes: tuple[FormChange, ...] = ()
    losses: tuple[str, ...] = ()
    """Content the preferred form would omit, shorten, or change elsewhere."""
    extra_pages: int = 0

    @override
    def __str__(self) -> str:
        head = f"{self.part} is {self.chosen}, not {self.preferred}: "
        match self.outcome:
            case FormOutcome.BLOCKED | FormOutcome.UNDECIDED:
                lines = [head + ("nothing fits" if self.outcome is FormOutcome.BLOCKED else "undecided")]
                if self.conflict is not None:
                    lines += [f"  {line}" for line in str(self.conflict).splitlines()]
            case FormOutcome.MISSED:
                lines = [head + "the search stopped before finding a layout that has it at no cost"]
            case FormOutcome.TRADED:
                lines = [head + "it would cost"]
                lines += [f"  {change}" for change in self.changes if change.worse]
                lines += [f"  {loss}" for loss in self.losses]
                if self.extra_pages:
                    lines.append(f"  {self.extra_pages} more page turns")
                if len(lines) == 1:
                    lines[0] = head + "both fit, and the planner's page goals favour the current layout"
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class Explanation:
    """Either one conflict, or the parts that did not get their preferred form."""

    conflict: Conflict | None = None
    forms: tuple[FormExplanation, ...] = ()
    unexplained: tuple[Part, ...] = ()
    """Parts left out because the explanation ran out of work."""

    @override
    def __str__(self) -> str:
        if self.conflict is not None:
            return str(self.conflict)
        lines = [str(form) for form in self.forms]
        if self.unexplained:
            lines.append(f"Out of work before explaining {', '.join(map(str, self.unexplained))}.")
        return "\n".join(lines) or "Everything fits in its preferred form."


def explain[RenderTargetT, AdapterT, BodyT: scene.Body](
    rendered: DocumentLike[RenderTargetT],
    request: PlanRequest[BodyT, RenderTargetT, AdapterT],
    *,
    part: str | None = None,
    work_limit: int = DEFAULT_EXPLANATION_BUDGET,
) -> Explanation:
    """Explain what stops a document from fitting one message, or from looking its best.

    A document that `plan_spread` sends as several messages is explained as one, which
    shows what forced the split.

    Args:
        part: Explain only the part with this authored key, or this `/`-joined key path.
        work_limit: The planning work all variations may spend together.
    """
    if isinstance(request.composition, FixedComposition | AutomaticComposition):
        message = "explain needs the target's own composition rules"
        raise LayoutInvariantError(message)
    # Rules select by context, so they apply before parts are removed.
    document, _ = lower_rules(Document.of(rendered), request.localization)
    return _Explainer(document, request, work_limit).explain(part)


@dataclass(frozen=True, slots=True)
class _Form:
    occurrence: SemanticOccurrence[Any]
    chosen: str
    preferred: str
    rank: int
    effects: tuple[FidelityEffect, ...]


@dataclass(frozen=True, slots=True)
class _Fit[BodyT: scene.Body]:
    """A variation that was planned successfully, or the way it failed."""

    result: PlanResult[BodyT] | None = None
    failure: Failure | None = None
    diagnostics: SearchDiagnostics | None = None


type _Location = tuple[tuple[str, int], ...]

# Removing an entry from these leaves the rest meaningful. Removing an authored alternative
# would make a document harder to fit, so other nodes are kept or removed whole.
_SEPARABLE = (Container, Document, Wrapper, Fields, List, Table, Actions, ActionRow, Media, Items, Item, Details)


@dataclass(frozen=True, slots=True)
class _Slot:
    """A removable part, located by the fields and indexes that lead to it."""

    location: _Location
    value: object = field(compare=False, repr=False)
    parent: _Slot | None = field(compare=False, repr=False)

    def children(self) -> Iterator[Self]:
        """Yield the removable parts directly inside, looking through single-child wrappers."""

        def visit(value: object, location: _Location) -> Iterator[Self]:
            for name, child in _edges(value):
                if isinstance(child, tuple):
                    for index, entry in enumerate(child):
                        yield type(self)((*location, (name, index)), entry, self)
                else:
                    yield from visit(child, (*location, (name, 0)))

        yield from visit(self.value, self.location)


def _edges(value: object) -> Iterator[tuple[str, object]]:
    if isinstance(value, Contextual) or not isinstance(value, _SEPARABLE):
        return
    for name in Structure.of(value).child_fields():
        child = getattr(value, name)
        if child is not None and name != "columns":
            yield name, child


def _without[T](value: T, removed: Collection[_Location], location: _Location = ()) -> T:
    """Rebuild `value` without the removed parts.

    An empty group stands in for a removed node, so unkeyed siblings keep their identities.
    """
    updates: dict[str, object] = {}
    layout = Structure.of(value).layout
    for name, child in _edges(value):
        if isinstance(child, tuple):
            entries: list[object] = []
            for index, entry in enumerate(child):
                here = (*location, (name, index))
                if here not in removed:
                    entries.append(_without(entry, removed, here))
                elif name in layout:
                    entries.append(Group(()))
            if len(entries) != len(child) or any(new is not old for new, old in zip(entries, child, strict=True)):
                updates[name] = tuple(entries)
        elif (rebuilt := _without(child, removed, (*location, (name, 0)))) is not child:
            updates[name] = rebuilt
    return cast(T, replace(cast(Any, value), **updates)) if updates else value


class _Explainer[RenderTargetT, AdapterT, BodyT: scene.Body]:
    def __init__(
        self, document: Document[RenderTargetT], request: PlanRequest[BodyT, RenderTargetT, AdapterT], work_limit: int
    ) -> None:
        self.document = document
        self.request = request
        self.work = WorkBudget(work_limit)
        self.names = _Names(request.localization)

    def explain(self, part: str | None) -> Explanation:
        base = self.fit(self.document)
        if base.result is None:
            return Explanation(self.conflict(base))
        document = self.planned_document(base.result)
        if document is None:
            message = "content that depends on the displayed page has no fixed set of forms to explain"
            raise LayoutInvariantError(message)
        forms = self.forms(document, base.result)
        if part is None:
            wanted = [identity for identity, form in forms.items() if form.rank]
        else:
            keys = tuple(part.split("/"))
            wanted = [identity for identity in forms if _authored(identity.path)[-len(keys) :] == keys]
            if not wanted:
                message = f"no displayed part has the key {part!r}"
                raise LookupError(message)
        explanations: list[FormExplanation] = []
        unexplained: list[Part] = []
        for identity in wanted:
            if not forms[identity].rank:
                continue
            if self.work.remaining:
                explanations.append(self.form(identity, forms, base.result, document))
            else:
                unexplained.append(self.names.occurrence(forms[identity].occurrence))
        return Explanation(forms=tuple(explanations), unexplained=tuple(unexplained))

    def fit(self, document: Document[RenderTargetT], selections: Mapping[OccurrenceId, str] | None = None) -> _Fit:
        """Plan one variation within the remaining work, without caches that could hide a change."""
        spent = 0
        cut_short = False
        allowance = self.work.remaining
        try:
            _, _, options = prepare_request(document, self.request)
            cut_short = allowance < options.work_limit
            options = replace(
                options,
                selections={**options.selections, **(selections or {})},
                work_limit=max(1, min(options.work_limit, allowance)),
            )
            result = plan_request(
                document,
                replace(self.request, composition=options, mount=self.request.mounted),
                snapshot=ExactPlanCache(reuse=False),
            )
        except CompositionInfeasibleError as error:
            spent = error.diagnostics.work_used
            return _Fit(failure=Failure.INFEASIBLE, diagnostics=error.diagnostics)
        except CompositionUnsupportedError as error:
            spent = error.diagnostics.work_used
            return _Fit(failure=Failure.UNSUPPORTED, diagnostics=error.diagnostics)
        except LayoutSearchExhaustedError as error:
            diagnostics = error.diagnostics if isinstance(error, CompositionSearchExhaustedError) else None
            spent = allowance if cut_short or diagnostics is None else diagnostics.work_used
            return _Fit(failure=Failure.EXHAUSTED, diagnostics=diagnostics)
        else:
            spent = result.metrics.work_used
            return _Fit(result)
        finally:
            self.work.consume(min(max(1, spent), self.work.remaining))

    def conflict(
        self,
        failed: _Fit[BodyT],
        selections: Mapping[OccurrenceId, str] | None = None,
        *,
        target: Part | None = None,
    ) -> Conflict:
        """Remove parts until every one left is needed for the failure."""
        failure = failed.failure
        assert failure is not None
        removed: frozenset[_Location] = frozenset()

        def attempt(locations: Iterable[_Location]) -> _Fit[BodyT] | None:
            """Plan without these parts, or return None when that says nothing about them."""
            try:
                trial = self.fit(_without(self.document, removed.union(locations)), selections)
            except LayoutError, TypeError, ValueError:
                return None  # Not a valid document.
            # The explanation's own allowance cut this search short, so it is no evidence of a failure.
            return None if trial.failure is Failure.EXHAUSTED and not self.work.remaining else trial

        def still_fails(trial: _Fit[BodyT]) -> bool:
            # A smaller document can settle a failure that the full one was too large to prove.
            return trial.failure is failure or (failure is Failure.EXHAUSTED and trial.failure is Failure.INFEASIBLE)

        def shrink(slots: list[_Slot]) -> list[_Slot]:
            """Drop slots in ever smaller batches while the remainder fails at least as definitely."""
            nonlocal removed, failed, failure
            size = len(slots)
            while size and self.work.remaining:
                kept: list[_Slot] = []
                for batch in batched(slots, size, strict=False):
                    trial = attempt(slot.location for slot in batch) if self.work.remaining else None
                    if trial is not None and still_fails(trial):
                        removed = removed.union(slot.location for slot in batch)
                        failed, failure = trial, trial.failure
                    else:
                        kept.extend(batch)
                slots = kept
                size = min(size // 2, len(slots))
            return slots

        members: list[_Slot] = []
        frontier = shrink(list(_Slot((), self.document, None).children()))
        while frontier:
            inner = [(slot, tuple(slot.children())) for slot in frontier]
            survivors = shrink([child for _, children in inner for child in children])
            occupied = {slot.parent for slot in survivors}
            # Name a container instead of listing its contents when all of them are needed.
            whole = {
                slot
                for slot, children in inner
                if slot not in occupied or all(child in survivors for child in children)
            }
            members.extend(slot for slot, _ in inner if slot in whole)
            frontier = [slot for slot in survivors if slot.parent not in whole]

        unverified: list[_Slot] = []
        pending, members = list(dict.fromkeys(members)), []
        while pending:
            slot = pending.pop(0)
            trial = attempt((slot.location,)) if self.work.remaining else None
            if trial is None and slot.parent is not None and slot.parent.location and self.work.remaining:
                # Some containers cannot be empty. Name the container if nothing else in it is needed.
                outer = attempt((slot.parent.location,))
                if outer is not None and outer.result is not None and slot.parent not in members:
                    alone = not any(other.parent == slot.parent for other in (*pending, *members))
                    if alone:
                        members.append(slot.parent)
                        continue
            if trial is not None and still_fails(trial):
                # Fitting can depend on combinations, so a smaller remainder reopens the others.
                removed |= {slot.location}
                failed, failure = trial, trial.failure
                pending, members, unverified = [*members, *pending], [], []
                continue
            members.append(slot)
            if trial is None or trial.result is None:
                unverified.append(slot)

        assert failure is not None
        try:
            graph = self.graph(self.document)
        except LayoutInvariantError:
            # Contextual or unsupported content has no index before planning; name parts by location.
            graph = None
        parts = {slot: self.names.slot(slot, graph) for slot in members}
        if target is not None:
            # Forcing a form requires the target, so its own removal cannot be tried.
            holds = {slot for slot, part in parts.items() if target.path[: len(part.path)] == part.path}
            parts = {slot: target if slot in holds else part for slot, part in parts.items()}
            unverified = [slot for slot in unverified if slot not in holds]
        return Conflict(
            tuple(dict.fromkeys(parts.values())),
            failure,
            *_causes(failed.diagnostics),
            unverified=tuple(dict.fromkeys(parts[slot] for slot in unverified)),
        )

    def planned_document(self, result: PlanResult[BodyT]) -> Document[RenderTargetT] | None:
        """Return the document after contextual content and target vocabulary were resolved."""
        for update in result.session_updates:
            if isinstance(update, RetainedCompositionUpdate) and update.state is not None:
                return update.state.document
        document, _, _ = prepare_request(self.document, self.request)
        try:
            self.graph(document)
        except LayoutInvariantError:
            return None
        return document

    @staticmethod
    def graph(document: Document[Any]) -> SemanticGraph[Any, Any]:
        return semantic_graph(Group(document.children, key=document.key or "@document"))

    def forms(self, document: Document[RenderTargetT], result: PlanResult[BodyT]) -> dict[OccurrenceId, _Form]:
        """Rank the chosen form of every displayed part among the forms its target offered."""
        _, rules, options = prepare_request(document, self.request)
        graph = self.graph(document)
        root = SemanticOccurrence(
            OccurrenceId(("root",)), graph, next(ref for ref, unit in graph.units.items() if unit.parent is None)
        )
        context = planning_context(self.request, options, WorkBudget(options.work_limit), document.assets)
        explorer = OfferExplorer(root, rules, context, {}, [], set(), ())
        selected = dict(result.report.selected_offers)
        forms: dict[OccurrenceId, _Form] = {}
        pending = [root]
        while pending:
            occurrence = pending.pop()
            offers = explorer.discover(occurrence).offers
            key = selected.get(occurrence.identity)
            ranks = dense_ranks(tuple(offer.preference for offer in offers))
            chosen = next(((offer, rank) for offer, rank in zip(offers, ranks, strict=True) if offer.key == key), None)
            if chosen is None:
                continue
            offer, rank = chosen
            best = min(zip(ranks, (item.key for item in offers), strict=True))[1]
            forms[occurrence.identity] = _Form(occurrence, offer.key, best, rank, offer.effects)
            pending.extend(reversed(offer.children))
        return forms

    def form(
        self,
        identity: OccurrenceId,
        forms: Mapping[OccurrenceId, _Form],
        base: PlanResult[BodyT],
        document: Document[RenderTargetT],
    ) -> FormExplanation:
        """Force the preferred form and report what fails or what gets worse."""
        form = forms[identity]
        part = self.names.occurrence(form.occurrence)
        selections = {identity: form.preferred}
        forced = self.fit(self.document, selections)
        if forced.result is None:
            conflict = self.conflict(forced, selections, target=part)
            outcome = FormOutcome.BLOCKED if forced.failure is Failure.INFEASIBLE else FormOutcome.UNDECIDED
            # A smaller remainder can be proven infeasible even when the whole search ran out.
            if conflict.failure is Failure.INFEASIBLE:
                outcome = FormOutcome.BLOCKED
            return FormExplanation(part, form.chosen, form.preferred, outcome, conflict)
        after = self.forms(self.planned_document(forced.result) or document, forced.result)
        changes = tuple(
            FormChange(
                self.names.occurrence((old or new).occurrence),  # type: ignore[union-attr]
                old.chosen if old else None,
                new.chosen if new else None,
                (new.rank if new else 0) > (old.rank if old else 0) or (key == identity and new is None),
            )
            for key in dict.fromkeys((*forms, *after))
            for old, new in ((forms.get(key), after.get(key)),)
            if (old.chosen if old else None) != (new.chosen if new else None) and (key != identity or new is None)
        )
        before_losses = {effect for item in forms.values() for effect in item.effects}
        losses = tuple(
            dict.fromkeys(
                self.names.loss(effect, form.occurrence.graph)
                for item in after.values()
                for effect in item.effects
                if effect not in before_losses
            )
        )
        pages = sum(region.pages for region in forced.result.report.regions) - sum(
            region.pages for region in base.report.regions
        )
        costly = any(change.worse for change in changes) or bool(losses) or pages > 0
        complete = base.report.search is not None and base.report.search.optimal
        return FormExplanation(
            part,
            form.chosen,
            form.preferred,
            FormOutcome.TRADED if costly or complete else FormOutcome.MISSED,
            changes=changes,
            losses=losses,
            extra_pages=max(0, pages),
        )


# The runtime numbers unkeyed component placements and prefixes the keys inside them.
_GENERATED_PLACEMENT = re.compile(r"(?:child-\d+(?:\.|$))+")


def _authored(path: Iterable[str]) -> tuple[str, ...]:
    """Drop the keys the framework invented for unkeyed and structural nodes."""
    keys = (_GENERATED_PLACEMENT.sub("", key) for key in path if not is_automatic(key))
    return tuple(key for key in keys if key)


_KINDS: Mapping[type, str] = {
    Alternatives: "choice of",
    ActionRow: "action row",
    ComponentPlacement: "component",
}


class _Names:
    """Name parts by authored key path, or by their opening words when they have no key."""

    def __init__(self, localization: Localization) -> None:
        self.localization = localization

    def occurrence(self, occurrence: SemanticOccurrence[Any]) -> Part:
        unit = occurrence.graph.units[occurrence.reference]
        return self.part(occurrence.identity.path, unit.value)

    def slot(self, slot: _Slot, graph: SemanticGraph[Any, Any] | None) -> Part:
        for reference, unit in graph.units.items() if graph is not None else ():
            value = unit.value.item if isinstance(unit.value, ItemBranch) else unit.value
            if value is slot.value:
                return self.part(("root", *reference.keys[1:]), value)
        return self.part(("root", *(f"@{name}{index}" for name, index in slot.location)), slot.value)

    def loss(self, effect: FidelityEffect, graph: SemanticGraph[Any, Any]) -> str:
        unit = graph.units.get(effect.source)
        if unit is not None and isinstance(unit.value, FieldPart) and unit.parent is not None:
            unit = graph.units[unit.parent]
        source = (
            str(self.part(("root", *unit.reference.keys[1:]), unit.value))
            if unit is not None
            else "/".join(effect.source.keys[1:])
        )
        match effect:
            case Omission():
                return f"omits {source}"
            case Shortening(max_chars=limit):
                return f"shortens {source} to {limit} characters"
            case _:
                return f"changes {source}"

    def part(self, path: tuple[str, ...], value: object) -> Part:
        while isinstance(value, Wrapper):
            value = value.node
        kind = _KINDS.get(type(value), type(value).__name__.lower())
        keys = _authored(path[1:])
        if _authored(path[-1:]):
            return Part(path, f"{kind} {'/'.join(keys)}")
        words = self.words(value)
        place = f" in {'/'.join(keys)}" if keys else ""
        return Part(path, f"{kind} “{words}”{place}" if words else f"{kind} at {'/'.join(path[1:])}")

    def words(self, value: object) -> str:
        """Quote the first heading, label, or text found in reading order."""
        pending = [value]
        while pending:
            node = pending.pop(0)
            if isinstance(node, TableCell | FieldPart):
                return self.short(node.content)
            for name in ("heading", "label", "summary", "content", "value"):
                text = getattr(node, name, None)
                if text is None:
                    continue
                try:
                    return self.short(getattr(text, "content", text))
                except AttributeError, TypeError:
                    continue
            pending[:0] = [child for _, child in Structure.children(node)]
        return ""

    def short(self, text: Any) -> str:
        content = " ".join(Text(text).document(self.localization).content.split())
        return content if len(content) <= 40 else f"{content[:39]}…"


def _causes(diagnostics: SearchDiagnostics | None) -> tuple[tuple[Overflow, ...], tuple[str, ...]]:
    """Summarise each exceeded limit by its closest try, preferring proven minimums."""
    if diagnostics is None:
        return (), ()
    if diagnostics.unavoidable_overflow:
        return tuple(
            Overflow(str(item.axis), item.used, item.capacity, minimum=True)
            for item in diagnostics.unavoidable_overflow
        ), ()
    closest: dict[str, Overflow] = {}
    reasons: dict[str, None] = {}
    violations: tuple[CandidateViolation, ...] = diagnostics.violations
    for violation in violations:
        match violation:
            case (
                CapacityExceeded(axis=limit, used=used, capacity=capacity)
                | LocalCapacityExceeded(limit=limit, used=used, capacity=capacity)
            ):
                name = str(limit)
                if name not in closest or used - capacity < closest[name].used - closest[name].capacity:
                    closest[name] = Overflow(name, used, capacity)
            case ConstraintViolation(constraint=reason):
                reasons[reason] = None
            case _:
                reasons[violation.feature] = None
    return tuple(closest.values()), tuple(reasons)


__all__ = [
    "DEFAULT_EXPLANATION_BUDGET",
    "Conflict",
    "Explanation",
    "Failure",
    "FormChange",
    "FormExplanation",
    "FormOutcome",
    "Overflow",
    "Part",
    "explain",
]
