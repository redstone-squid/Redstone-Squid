"""Open and recover existing build editors through their current routes.

Retained submission-draft editing is covered in ``test_draft_editor.py``.
"""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from typing import Any, cast, override

import discord

import squid_ui.ext.discord as sd
from squid.bot.submission.ui.build_edit import BuildEditScreen
from squid.bot.submission.ui.controls import edit_build
from squid.bot.utils.web import MediaPreviewClient
from squid.core.accounts.application import AccountService
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account
from squid.core.actors import Actor
from squid.core.builds.application import BuildService
from squid.core.builds.application.staged_edits import StagedAnswers, StagedBuildEdits
from squid.core.builds.domain import BuildStatus
from squid.core.builds.form import FormManifest, build_edit_manifest
from squid.core.builds.models import Door
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.domain import CheckMode, Decision, PermissionCheck, PermissionNode, Reason
from squid.core.permissions.domain.models import RolePermissionSubject
from squid.core.settings.application import SettingsService
from squid.core.submissions.application import FormOptionSet, SubmissionFormService
from squid_reactivity import transaction
from squid_ui.ext.discord.testing import InteractionHarness
from tests.support.build_edit_runner import EDIT_OPTIONS
from tests.support.discord import make_layout_bot
from tests.support.services import bot_application


def _interaction(client: Any, *, user_id: int = 7) -> discord.Interaction[Any]:
    interaction = InteractionHarness(user_id=user_id).source
    interaction.client = client
    interaction.guild = None
    interaction.guild_id = None
    interaction.guild_locale = None
    interaction.locale = "en-US"
    return cast(discord.Interaction[Any], interaction)


class StubBuilds(BuildService):
    """The build lookup used by editor routes."""

    def __init__(self, build: Any) -> None:
        self._build = build
        self.gets = 0

    @override
    async def get(self, build_id: int) -> Any:
        self.gets += 1
        return self._build


class StagedEdits(StagedBuildEdits):
    def __init__(self) -> None:
        self.answers: StagedAnswers = {}

    @override
    async def get(self, build_id: int) -> StagedAnswers:
        return self.answers

    @override
    async def save(self, build_id: int, answers: StagedAnswers) -> None:
        self.answers = answers


class Forms(SubmissionFormService):
    def __init__(self) -> None:
        pass

    @override
    async def edit_manifest(self, *, locale: str | None) -> FormManifest:
        return build_edit_manifest()

    @override
    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet:
        return FormOptionSet(source, category, 1, EDIT_OPTIONS.get(source, ()))


class SettingsRecorder(SettingsService):
    def __init__(self) -> None:
        pass

    @override
    async def get_locale(self, server_id: int) -> str | None:
        return None


class AccountRecorder(AccountService):
    def __init__(self, account_id: int | None) -> None:
        self.account_id = account_id

    @override
    async def account_id_for_identity(self, provider: IdentityProvider, subject: str) -> int | None:
        return self.account_id

    @override
    async def get_account_by_identity(self, provider: IdentityProvider, subject: str) -> Account | None:
        return None if self.account_id is None else Account(id=self.account_id)


class PermissionRecorder(PermissionService):
    def __init__(self, allowed: bool) -> None:
        self.allowed = allowed

    @override
    async def check(
        self,
        subject: Actor | RolePermissionSubject,
        *nodes: PermissionNode | str,
        uow: PermissionUnitOfWork | None = None,
        mode: CheckMode = "all",
    ) -> PermissionCheck:
        return PermissionCheck(
            tuple(Decision(str(node), allowed=self.allowed, reason=Reason.DEFAULT) for node in nodes), mode=mode
        )


class AccountIdResolver:
    def __init__(self, account_id: int | None) -> None:
        self.account_id = account_id

    async def resolve(self, accounts: Callable[[], AccountService], discord_id: int) -> int | None:
        return self.account_id


class OwnerCheck:
    async def __call__(self, user: object) -> bool:
        return False


@asynccontextmanager
async def _bot(build: Any, *, allowed: bool = True, account_id: int | None = 1) -> AsyncGenerator[Any]:
    bot = make_layout_bot(
        application=bot_application(
            settings=SettingsRecorder(),
            accounts=AccountRecorder(account_id),
            permissions=PermissionRecorder(allowed),
            builds=StubBuilds(build),
            staged_build_edits=StagedEdits(),
            submission_forms=Forms(),
            published_build_media=None,
        ),
        account_ids=AccountIdResolver(account_id),
        is_owner=OwnerCheck(),
        media_previews=MediaPreviewClient(),
    )
    async with bot.ui.running():
        yield bot


async def _run(bot: Any) -> discord.Interaction[Any]:
    interaction = _interaction(bot)
    await edit_build(await sd.request(interaction), 1)
    return interaction


def _sent_view(interaction: discord.Interaction[Any]) -> Any:
    """Read the view from the initial send, follow-up, or original-response edit."""
    source = cast(Any, interaction)
    call = (
        source.response.send_message.await_args
        or source.followup.send.await_args
        or source.edit_original_response.await_args
    )
    return call.kwargs["view"]


def _component(view: Any) -> BuildEditScreen | None:
    message_root = getattr(view, "_root", None)
    component = getattr(message_root, "component", None)
    return component if isinstance(component, BuildEditScreen) else None


def _door() -> Door:
    return Door(id=1, submission_status=BuildStatus.PENDING, submitter_account_id=1)


async def test_edit_route_opens_the_workspace() -> None:
    async with _bot(_door()) as bot:
        assert _component(_sent_view(await _run(bot))) is not None


async def test_someone_else_without_the_node_is_denied() -> None:
    async with _bot(_door(), allowed=False, account_id=99) as bot:
        assert _component(_sent_view(await _run(bot))) is None


async def test_reopening_an_expired_editor_restores_changes_to_fields_nobody_else_changed() -> None:
    build = Door(
        id=1,
        submission_status=BuildStatus.PENDING,
        submitter_account_id=1,
        description="Old",
        display_name="Old name",
    )
    async with _bot(build, allowed=False, account_id=1) as bot:
        view = _sent_view(await _run(bot))
        editor = _component(view)
        assert editor is not None
        with transaction() as tx:
            await editor.workspace.save_values(tx, {"description": "Mine", "display_name": "My name"})
        await view.on_timeout()
        assert "kept for a week" in str(editor.render())

        build.display_name = "Their name"
        build.revision += 1
        reopened = _component(_sent_view(await _run(bot)))

        assert reopened is not None
        assert reopened.workspace.changes() == {"description": "Mine"}
        assert "except for fields that changed since" in str(reopened.render())
