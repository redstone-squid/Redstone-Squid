"""Mapping an unofficial tag name onto an official tag across the builds that hold it."""

from collections.abc import Sequence
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.edits import BUILD_EDIT
from squid.core.builds.application.unofficial_tags import UnofficialTagMapping, mapped_state
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import Info
from squid.core.builds.models import Build, Door
from squid.core.edits.domain import EditCommand, Revision, RevisionConflictError
from squid.core.errors import ValidationError
from squid.core.tags.application.edits import ALIAS_EDIT
from tests.support.database import TEST_WORKER
from tests.support.tags import official_tag


def _door(build_id: int, info: Info | None = None) -> Build:
    door = Door(id=build_id, submission_status=BuildStatus.APPROVED, submitter_account_id=1)
    door.extra_info = info or {}
    return door


def test_a_mapped_restriction_leaves_the_unofficial_names_and_joins_the_restrictions() -> None:
    door = _door(1, {"unknown_restrictions": {"wiring_placement_restrictions": ["hand  wired", "Glassless"]}})
    tag = official_tag("Hand-wired", "wiring-placement")

    mapped = mapped_state(BuildState.of(door), "restriction", "Hand Wired", tag).spec

    assert mapped.miscellaneous_restrictions == ("Hand-wired",)
    assert mapped.unresolved.restrictions == (("wiring_placement_restrictions", "Glassless"),)


def test_a_mapped_showcase_name_becomes_a_showcase_tag_once() -> None:
    door = _door(1, {"unknown_showcase_tags": ["Speedrun"]})
    tag = official_tag("Speedrun", "pattern")
    tag.stable_key = "speedrun"

    state = mapped_state(BuildState.of(door), "showcase", "speedrun", tag)

    assert [item.key for item in state.showcase_tags] == ["speedrun"]
    assert state.spec.unresolved.showcase == ()


class _Queries:
    def __init__(self, builds: Sequence[Build], tag: object) -> None:
        self._builds = {build.id: build for build in builds}
        self._tag = tag

    async def unofficial_holders(self, kind: str, name: str) -> Sequence[int]:
        return tuple(self._builds)

    async def approved_tag(self, stable_key: str) -> object:
        return self._tag

    async def get(self, build_id: int, *, approved_only: bool = False) -> Build | None:
        return self._builds.get(build_id)


def _mapping(builds: Sequence[Build], tag: object, execute: AsyncMock) -> UnofficialTagMapping:
    queries = _Queries(builds, tag)

    @asynccontextmanager
    async def factory():
        yield SimpleNamespace(build_queries=queries, builds=queries)

    permissions = SimpleNamespace(require=AsyncMock())
    return UnofficialTagMapping(
        factory,  # type: ignore[arg-type]
        SimpleNamespace(execute=execute),  # type: ignore[arg-type]
        permissions,  # type: ignore[arg-type]
        actor=TEST_WORKER.effective,
    )


async def test_mapping_edits_each_holder_and_reports_the_ones_that_could_not_take_the_tag() -> None:
    builds = [
        _door(build_id, {"unknown_restrictions": {"miscellaneous_restrictions": ["Glassless"]}}) for build_id in (1, 2)
    ]
    tag = official_tag("No glass", "miscellaneous")
    commands: list[EditCommand] = []

    async def execute(command: EditCommand) -> None:
        commands.append(command)
        expected = command.expected[0]
        if command.kind == BUILD_EDIT and expected.target.key == "2":
            raise RevisionConflictError(Revision(expected.target, 4), 5)

    result = await _mapping(builds, tag, AsyncMock(side_effect=execute)).map("restriction", "Glassless", "no_glass")

    assert (result.mapped, result.failed) == ((1,), (2,))
    # Later submissions resolve the name through the alias.
    assert commands[0].kind == ALIAS_EDIT
    assert commands[1].values.unpack()["unresolved"] == {"restrictions": [], "patterns": [], "showcase": []}


async def test_mapping_refuses_a_tag_of_another_kind() -> None:
    with pytest.raises(ValidationError):
        await _mapping([_door(1)], official_tag("Spiral", "pattern"), AsyncMock()).map("restriction", "Glass", "spiral")
