"""Contributions to a single build's catalogue card."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from uuid import UUID

import squid_ui as sl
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


type Action = sl.semantic.Action[AppRequest] | sl.semantic.RoutedAction | sl.semantic.Link
type ActionGroup = Callable[[View], Iterable[Action]]

shortcuts = sl.ExtensionPoint[ActionGroup]("build shortcuts")
actions = sl.ExtensionPoint[ActionGroup]("build actions")
"""The actions behind More on approved builds. Other builds show them immediately."""
sections = sl.ExtensionPoint[Callable[[View], AppNode | None]]("build sections")
