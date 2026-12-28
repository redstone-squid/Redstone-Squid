"""Resolve candidate controls before each target accounts for their placement."""

from collections.abc import Callable
from dataclasses import dataclass, field

from squid_i18n import tree
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.capabilities import DiscordCapability
from squid_ui.ext.discord.limits import ComponentLimits
from squid_ui.ext.discord.planning.composition.constraints import button_violations, select_violations
from squid_ui.ext.discord.planning.composition.projection import resolve_button, resolve_select
from squid_ui.ext.discord.planning.realizations import PremiumRealization
from squid_ui.planning.composition import (
    CandidateViolation,
    LocalCapacityExceeded,
    OccurrenceId,
    PlanningContext,
    UnsupportedCapability,
)
from squid_ui.planning.realizations import ControlRealization, EntityRealization, SelectRealization
from squid_ui.target_types import Capability


@dataclass(slots=True)
class ControlProjection:
    limits: ComponentLimits
    context: PlanningContext
    violations: list[CandidateViolation]
    warnings: list[tuple[OccurrenceId, str]] = field(default_factory=list)

    def button(
        self, control: ControlRealization | PremiumRealization, identity: OccurrenceId
    ) -> scene.Button | scene.RoutedButton | scene.Link | scene.PremiumButton:
        if isinstance(control, PremiumRealization):
            if DiscordCapability.ACTIONS_PREMIUM not in self.context.capabilities:
                self.violations.append(UnsupportedCapability(identity, "Discord premium buttons"))
            if self.limits.row_buttons < 1:
                self.violations.append(LocalCapacityExceeded(identity, "row.buttons", 1, self.limits.row_buttons))
            return scene.PremiumButton(sku_id=control.sku_id)
        button = resolve_button(control)
        self.violations.extend(button_violations(button, self.limits, identity))
        return button

    def select(
        self, control: SelectRealization | EntityRealization, identity: OccurrenceId
    ) -> tuple[scene.Select | scene.RoutedSelect | scene.EntitySelect, str | None]:
        select = resolve_select(control.node, self.limits)
        if isinstance(control, EntityRealization) and Capability.ACTIONS_ENTITY not in self.context.capabilities:
            self.violations.append(UnsupportedCapability(identity, "native entity discovery"))
        self.violations.extend(select_violations(select, self.limits, identity))
        if isinstance(select, scene.Select | scene.RoutedSelect):
            captions = {(item.label, item.description or "", item.emoji) for item in select.options}
            if len(captions) < len(select.options):
                self.warnings.append((identity, "Some menu options look identical"))
        summary = None
        if isinstance(control, SelectRealization) and control.summaries is not None:
            summary = "\n".join(
                item.prefix + tree.markdown(item.nodes, discord=True, escape=self.context.escape_text)
                for item in control.summaries
            )
        return select, summary


class ButtonRows[T]:
    """Pack adjacent buttons, leaving each target to identify row boundaries."""

    def __init__(self, size: int, emit: Callable[[tuple[T, ...]], None]) -> None:
        self.size = size
        self.emit = emit
        self.pending: list[T] = []

    def append(self, item: T) -> None:
        self.pending.append(item)
        if len(self.pending) == self.size:
            self.flush()

    def flush(self) -> None:
        if self.pending:
            self.emit(tuple(self.pending))
            self.pending.clear()
