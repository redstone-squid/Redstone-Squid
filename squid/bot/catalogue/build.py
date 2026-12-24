"""Contributions to a single build's catalogue card.

Each action point is a layout group. The card shows the groups in the order declared here and keeps
contribution order inside a group, so actions whose relative order matters belong in different groups.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from uuid import UUID

import squid_ui as ui
from squid.bot.routes import AppNode, AppRequest
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build


@dataclass(frozen=True, slots=True)
class View:
    build: Build
    card: AppNode
    has_schematic: bool
    owners: Mapping[int, UUID]

    @property
    def id(self) -> int:
        assert self.build.id is not None
        return self.build.id

    @property
    def approved(self) -> bool:
        return self.build.submission_status is BuildStatus.APPROVED


type Action = (
    ui.semantic.Action[AppRequest] | ui.semantic.RoutedAction | ui.semantic.Link | ui.semantic.FormTrigger[AppRequest]
)
type ActionGroup = Callable[[View], Iterable[Action]]

primary = ui.ExtensionPoint[ActionGroup]("build primary action")
reading = ui.ExtensionPoint[ActionGroup]("build reading actions")
review = ui.ExtensionPoint[ActionGroup]("build review actions")
manage = ui.ExtensionPoint[ActionGroup]("build management actions")
related = ui.ExtensionPoint[ActionGroup]("build related actions")
flags = ui.ExtensionPoint[ActionGroup]("build flag actions")

main_row = (primary, reading)
more = (review, manage, related, flags)
"""Groups of the overflow menu on approved builds. Other builds show them immediately."""
sections = ui.ExtensionPoint[Callable[[View], AppNode | None]]("build sections")
