"""Access forms keep the revision displayed before a modal or confirmation opens."""

from typing import Any, cast, override
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import squid_ui as ui
from squid.bot.access.cog import ACCESS_NODES
from squid.bot.access.roles import _RoleWorkspace
from squid.bot.access.screen import AccessScreen
from squid.bot.app import RedstoneSquid
from squid.bot.utils.permissions import Grants
from squid.core.actors import Actor, UserActor
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import (
    EditCommand,
    EditOutcome,
    EditReceipt,
    EditResult,
    EditValues,
    Revision,
    require_revision,
)
from squid.core.permissions.application.administration import PermissionAdministrationService
from squid.core.permissions.application.edits import (
    ASSIGNMENT_EDIT,
    PATTERN_EDIT,
    PERMISSION_GRAPH,
    ROLE_DELETE,
    AssignmentValues,
    PatternValues,
)
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import PERM_GRANT_GUILD
from squid.core.permissions.models import PermissionRole
from squid.runtime import BotApplication
from squid_reactivity import transaction
from squid_ui.ext.discord.testing import stage
from squid_ui.testing import RecordingResponder, press, submit_event
from tests.support.acting import ActorBound
from tests.support.discord import FakeClient
from tests.support.edits import bound_revisions
from tests.support.grants import grants
from tests.support.services import bot_application


def submission(**values: object) -> ui.SubmitEvent[Any]:
    defaults = {"operation": "allow", "pattern": "squid.perm.node.view", "scope": "guild", "reason": ""}
    return submit_event(values or defaults)


class PermissionEdits(ActorBound, EditRunner):
    def __init__(self, revision: int = 7) -> None:
        self.revision = revision
        self.commands: list[EditCommand] = []
        self.admin = AsyncMock(spec=PermissionAdministrationService)
        self.admin.resolve_actor.return_value = UserActor(account_id=1, highest_permission_rank=100)
        self.admin.revision.side_effect = lambda: self.revision
        self.admin.roles.return_value = ()
        self.admin.audit.return_value = ()

    @override
    async def execute(self, command: EditCommand) -> EditResult:
        actor = self.acting_actor()
        self.commands.append(command)
        (expected,) = bound_revisions(command)
        require_revision(expected, self.revision)
        self.revision += 1
        revisions = (Revision(PERMISSION_GRAPH, self.revision),)
        final = command.kind == ROLE_DELETE
        receipt = EditReceipt(command, EditValues.of({}), command.values, revisions, final=final)
        return EditResult(
            EditOutcome(command.operation_id, actor.key, command.fingerprint, revisions, changed=True, final=final),
            receipt,
        )


def in_guild(application: BotApplication) -> RedstoneSquid:
    """A bot serving `application` in a guild where every role and member still exists."""
    guild = MagicMock(spec=discord.Guild)
    return FakeClient.serving(application, get_guild=lambda _guild_id: guild)


async def admin_actor() -> Actor:
    return UserActor(account_id=1)


async def test_selected_role_assignment_does_not_resolve_a_new_role_with_the_same_slug() -> None:
    edits = PermissionEdits()
    screen = AccessScreen(
        in_guild(bot_application(permission_admin=edits.admin, edits=edits)),
        guild_id=42,
        guild_name="Server",
        account_id=2,
        discord_role_id=None,
        subject_label="Member",
        grants=grants(*ACCESS_NODES),
        actor=admin_actor,
    )
    event = submission(operation="assign", scope="guild", reason="")
    with transaction():
        await screen.subject._change_assignment(
            event, target=screen.subject._access_target(7), role=PermissionRole(id=15, slug="original", name="Original")
        )
        assert not edits.commands
    with transaction():
        assert screen.confirmation.pending is not None
        await press(screen.confirmation.pending, "review.confirm")
    edits.admin.role.assert_not_called()
    (command,) = edits.commands
    assert command.kind == ASSIGNMENT_EDIT
    assert command.expected == (Revision(PERMISSION_GRAPH, 7),)
    assert AssignmentValues.model_validate_json(command.values.encoded).role_id == 15


@pytest.mark.parametrize("authorized", [True, False])
async def test_custom_role_pattern_uses_selected_identity_and_rechecks_permission(authorized: bool) -> None:
    edits = PermissionEdits()
    screen = AccessScreen(
        FakeClient.serving(bot_application(permission_admin=edits.admin, edits=edits)),
        guild_id=42,
        guild_name="Server",
        account_id=2,
        discord_role_id=None,
        subject_label="Member",
        grants=grants(*ACCESS_NODES, current=authorized),
        actor=admin_actor,
    )
    event = submission(operation="exclude", pattern="build.*.view")
    with transaction():
        await _RoleWorkspace(screen.roles, 15)._custom_role_pattern(7, event)
    edits.admin.role.assert_not_called()
    if authorized:
        (command,) = edits.commands
        assert command.kind == PATTERN_EDIT
        assert command.expected == (Revision(PERMISSION_GRAPH, 7),)
        values = PatternValues.model_validate_json(command.values.encoded)
        assert (values.role_id, values.pattern) == (15, "build.*.view")
    else:
        assert not edits.commands
        assert len(cast(RecordingResponder, event.responder).notices) == 1


async def test_revoked_grant_cannot_confirm_review() -> None:
    edits = PermissionEdits()
    granted = True

    async def check(_node: PermissionNode) -> bool:
        return granted

    screen = AccessScreen(
        in_guild(bot_application(permission_admin=edits.admin, edits=edits)),
        guild_id=42,
        guild_name="Server",
        account_id=2,
        discord_role_id=None,
        subject_label="Alex",
        grants=Grants(frozenset({PERM_GRANT_GUILD}), check),
        actor=admin_actor,
    )
    async with stage(screen) as staged:
        form = await staged.press("Advanced permission pattern", expect="form")
        await form.submit({"operation": "allow", "pattern": "squid.perm.node.view"})
        assert "## Review access change" in staged.texts()
        assert staged.has_text("Alex")
        granted = False
        await staged.press("Allow action")
        assert not staged.has_text("Review access change")
    assert not edits.commands
