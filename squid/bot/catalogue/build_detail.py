"""Contributions to a single build's catalogue card."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

import squid_ui as sl
from squid.bot.routes import AppNode, AppRequest
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build


@dataclass(frozen=True, slots=True)
class BuildView:
    build: Build
    has_schematic: bool
    expanded: bool

    @property
    def id(self) -> int:
        assert self.build.id is not None
        return self.build.id

    @property
    def approved(self) -> bool:
        return self.build.submission_status is BuildStatus.APPROVED


type BuildAction = sl.semantic.Action[AppRequest] | sl.semantic.RoutedAction | sl.semantic.Link

build_actions = sl.ExtensionPoint[Callable[[BuildView], Iterable[BuildAction]]]("build actions")
build_sections = sl.ExtensionPoint[Callable[[BuildView], AppNode | None]]("build sections")
