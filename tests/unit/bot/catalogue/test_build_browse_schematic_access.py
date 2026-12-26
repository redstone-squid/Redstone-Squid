"""Check which actors the Discord build browser lets use a build's featured schematic."""

from dataclasses import dataclass, field, replace
from typing import Any, cast, override

import pytest
from whenever import Instant

from squid.bot.catalogue.schematics.tools import SchematicTools
from squid.bot.utils.permissions import Grants
from squid.core.actors import ActingContext, AnonymousActor, UserActor, current_acting_context
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import BUILD_SCHEMATIC_DOWNLOAD_PRIVATE, BUILD_SCHEMATIC_VIEW_PRIVATE
from squid.core.schematics.application import SchematicPublication, SchematicService, StoredSchematic
from squid.core.schematics.domain import SchematicLicense, SchematicVisibility
from tests.support.discord import FakeClient
from tests.support.services import bot_application
from tests.unit.schematics.fakes import make_analysis

UPLOADER_ID = 11
OTHER_ID = 12


def _stored(publication: SchematicPublication) -> StoredSchematic:
    return StoredSchematic(
        id=3,
        build_id=7,
        file_sha256="a" * 64,
        is_primary=True,
        original_filename=None,
        analysis=make_analysis(),
        publication=publication,
        uploaded_by_account_id=UPLOADER_ID,
    )


PRIVATE = _stored(SchematicPublication(visibility=SchematicVisibility.REVIEWER_ONLY))
PUBLIC = _stored(
    SchematicPublication(
        visibility=SchematicVisibility.PUBLIC_DOWNLOAD,
        license=SchematicLicense.CC0_1_0,
        rights_attested_at=Instant.from_utc(2026, 1, 1),
        rights_attested_by_account_id=UPLOADER_ID,
        published_at=Instant.from_utc(2026, 1, 1),
    )
)
VIEW_ONLY = replace(
    PUBLIC, publication=replace(PUBLIC.publication, visibility=SchematicVisibility.PUBLIC_VIEW, license=None)
)
WITHDRAWN = replace(PUBLIC, publication=replace(PUBLIC.publication, withdrawn_at=Instant.from_utc(2026, 2, 1)))


@dataclass
class _Event:
    notices: list[object] = field(default_factory=list)

    async def notice(self, text: object) -> None:
        self.notices.append(text)


class FeaturedSchematics(SchematicService):
    def __init__(self, stored: StoredSchematic | None) -> None:
        self.stored = stored

    @property
    @override
    def available(self) -> bool:
        return True

    @override
    async def featured_for_build(self, build_id: int) -> StoredSchematic | None:
        assert build_id == 7
        return self.stored


def _detail(stored: StoredSchematic | None, *, held: set[str]) -> SchematicTools:
    async def authorize(node: PermissionNode) -> bool:
        return node.name in held

    return SchematicTools(
        7,
        client=FakeClient.serving(bot_application(schematics=FeaturedSchematics(stored))),
        grants=Grants(frozenset(), authorize),
    )


@pytest.mark.parametrize("node", [BUILD_SCHEMATIC_DOWNLOAD_PRIVATE, BUILD_SCHEMATIC_VIEW_PRIVATE])
async def test_public_schematics_are_open_to_everyone(node: PermissionNode) -> None:
    with current_acting_context.set(ActingContext.direct(AnonymousActor())):
        event = _Event()

        assert await _detail(PUBLIC, held=set())._primary(cast(Any, event), node) is PUBLIC  # pyright: ignore[reportPrivateUsage]
        assert event.notices == []


@pytest.mark.parametrize("stored", [PRIVATE, WITHDRAWN, VIEW_ONLY])
async def test_schematics_not_offered_for_download_are_refused_without_a_grant(stored: StoredSchematic) -> None:
    with current_acting_context.set(ActingContext.direct(UserActor(account_id=OTHER_ID))):
        event = _Event()

        result = await _detail(stored, held=set())._primary(  # pyright: ignore[reportPrivateUsage]
            cast(Any, event), BUILD_SCHEMATIC_DOWNLOAD_PRIVATE
        )

        assert result is None
        assert len(event.notices) == 1


async def test_the_uploader_may_use_their_own_non_public_schematic() -> None:
    with current_acting_context.set(ActingContext.direct(UserActor(account_id=UPLOADER_ID))):
        result = await _detail(PRIVATE, held=set())._primary(  # pyright: ignore[reportPrivateUsage]
            cast(Any, _Event()), BUILD_SCHEMATIC_DOWNLOAD_PRIVATE
        )

        assert result is PRIVATE


async def test_an_anonymous_actor_never_matches_a_legacy_row_without_an_uploader() -> None:
    with current_acting_context.set(ActingContext.direct(AnonymousActor())):
        legacy = replace(PRIVATE, uploaded_by_account_id=None)

        result = await _detail(legacy, held=set())._primary(  # pyright: ignore[reportPrivateUsage]
            cast(Any, _Event()), BUILD_SCHEMATIC_VIEW_PRIVATE
        )

        assert result is None
