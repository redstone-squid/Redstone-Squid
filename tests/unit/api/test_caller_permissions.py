"""Credential scopes and account authority must both permit an HTTP operation."""

from typing import Literal
from unittest.mock import AsyncMock

import pytest
from pytest_mock import MockerFixture

from squid.api.security import UNBOUNDED, Caller
from squid.core.actors import ServiceActor, UserActor
from squid.core.permissions.application.ports import SubjectRecords
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain import Effect, Reason
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_VIEW_PENDING
from squid.core.permissions.models import PermissionGrant


@pytest.mark.parametrize("account_id", [None, 7])
async def test_a_credential_without_the_node_cannot_use_account_authority(
    mocker: MockerFixture, account_id: int | None
) -> None:
    permissions = mocker.create_autospec(PermissionService, instance=True)
    caller = Caller(kind="service", subject="key", account_id=account_id)

    assert not await caller.allows(permissions, BUILD_SUBMISSION_VIEW_PENDING)
    permissions.require.assert_not_called()


async def test_an_ownerless_service_credential_uses_its_own_authority(mocker: MockerFixture) -> None:
    permissions = mocker.create_autospec(PermissionService, instance=True)
    caller = Caller(kind="service", subject="bootstrap", nodes=UNBOUNDED)

    assert await caller.allows(permissions, BUILD_SUBMISSION_VIEW_PENDING)
    permissions.require.assert_not_called()


@pytest.mark.parametrize("owner", [None, 7])
async def test_core_permission_checks_enforce_the_service_credentials_ceiling(owner: int | None) -> None:
    actor = Caller(kind="service", subject="api-key:42", account_id=owner).to_actor()
    assert actor.credential_reference == "api-key:42"
    if owner is None:
        assert isinstance(actor, ServiceActor)
        assert actor.service_id == "api-key:42"
    else:
        assert isinstance(actor, UserActor)
        assert actor.account_id == owner
    uow = AsyncMock()
    uow.__aenter__.return_value = uow
    if isinstance(actor, UserActor):
        grant = PermissionGrant(pattern="**", effect=int(Effect.ALLOW), subject_account_id=actor.require_account_id())
        uow.permissions.load_for_subject.return_value = SubjectRecords(subject=actor, epoch=1, grants=(grant,))
    permissions = PermissionService(uow_factory=lambda: uow)
    check = await permissions.check(actor, BUILD_SUBMISSION_VIEW_PENDING)
    assert not check.allowed
    assert check.decisions[0].reason is Reason.CREDENTIAL


@pytest.mark.parametrize("kind", ["account", "cli", "minecraft_player"])
def test_scoped_account_sessions_carry_their_ceiling_into_core(
    kind: Literal["account", "cli", "minecraft_player"],
) -> None:
    caller = Caller(kind=kind, subject="session:42", account_id=7, nodes=frozenset())
    assert caller.context().effective.credential_limit == frozenset()
    assert (
        Caller(kind=kind, subject="session:43", account_id=7, nodes=UNBOUNDED).context().effective.credential_limit
        is None
    )
