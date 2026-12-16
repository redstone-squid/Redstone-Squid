"""Contributions to a single build's catalogue card. The card orders actions by key, not install order."""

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


type Action = ui.semantic.Action[AppRequest] | ui.semantic.RoutedAction | ui.semantic.Link
type ActionGroup = Callable[[View], Iterable[Action]]

shortcuts = ui.ExtensionPoint[ActionGroup]("build shortcuts")
actions = ui.ExtensionPoint[ActionGroup]("build actions")
"""The actions behind More on approved builds. Other builds show them immediately."""
sections = ui.ExtensionPoint[Callable[[View], AppNode | None]]("build sections")
