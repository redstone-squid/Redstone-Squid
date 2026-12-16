"""Search the catalogue for an open editor through /search."""

from typing import override

from squid.core.accounts.domain import PrivacyNoticeReceipt
from squid.core.actors import Actor
from squid.core.builds.application import BuildService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.form import FormManifest, build_edit_manifest
from squid.core.builds.models import Build, Door
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.domain import CheckMode, Decision, PermissionCheck, PermissionNode, Reason
from squid.core.permissions.domain.models import RolePermissionSubject
from squid.core.submissions.application import FormOptionSet, SubmissionFormService
from squid.core.suggestions.application import SuggestionRegistry, SuggestionService, SuggestionSource
from squid.core.suggestions.domain import SourceKind
from squid.core.suggestions.infrastructure.providers.static import StaticProvider
from tests.e2e.discord.environment import command_environment, displayed_text
from tests.support.accounts import FakeAccountRepository, InMemoryAccountService
from tests.support.database import TEST_WORKER
from tests.support.services import bot_application


class OneBuild(BuildService):
    def __init__(self, build: Build) -> None:
        self.build = build

    @override
    async def get(self, build_id: int) -> Build:
        return self.build


class EditForms(SubmissionFormService):
    def __init__(self) -> None:
        pass

    @override
    async def edit_manifest(self, *, locale: str | None) -> FormManifest:
        return build_edit_manifest()

    @override
    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet:
        return FormOptionSet(source, category, 1, ())


class Allowed(PermissionService):
    def __init__(self) -> None:
        pass

    @override
    async def check(
        self,
        subject: Actor | RolePermissionSubject,
        *nodes: PermissionNode | str,
        uow: PermissionUnitOfWork | None = None,
        mode: CheckMode = "all",
    ) -> PermissionCheck:
        return PermissionCheck(
            tuple(Decision(str(node), allowed=True, reason=Reason.DEFAULT) for node in nodes), mode=mode
        )


async def test_a_pattern_picked_in_search_autocomplete_joins_the_open_editor() -> None:
    accounts = FakeAccountRepository()
    patterns = SuggestionSource(
        id="approved_patterns",
        provider=StaticProvider.labelled([("full_lamp", "Full Lamp"), ("regular", "Regular")]),
        kind=SourceKind.ENUMERABLE,
    )
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        builds=OneBuild(Door(id=1, submission_status=BuildStatus.PENDING, submitter_account_id=7)),
        submission_forms=EditForms(),
        permissions=Allowed(),
        suggestions=SuggestionService(SuggestionRegistry.of((patterns,)), actor=TEST_WORKER.effective),
    )
    async with command_environment("squid.bot.submission.cog", "squid.bot.navigation.cog", application=application) as (
        _,
        env,
    ):
        author = env.guild.add_member(env.create_user("author"))
        accounts.seed_account(author.id, account_id=7, consent=PrivacyNoticeReceipt.grant_current())
        channel = env.guild.create_text_channel("builds")

        opened = await author.slash(channel, "open", address="/builds/1/edit")
        assert opened.response is not None
        editor = opened.response
        assert not any("Full Lamp" in line for line in displayed_text(editor.message))
        hint = await author.click(editor.message, label="Search patterns")
        assert hint.response is not None
        assert any("</search:" in line for line in displayed_text(hint.response.message))

        choices = await author.autocomplete(channel, "search", "query", "lamp")
        assert [choice["name"] for choice in choices] == ["Full Lamp → Build #1 patterns"]
        picked = await author.slash(channel, "search", query=choices[0]["value"])
        assert picked.response is not None
        assert any("Added Full Lamp to build #1." in line for line in displayed_text(picked.response.message))
        assert any("Full Lamp" in line for line in displayed_text(editor.message))

        typed = await author.slash(channel, "search", query="regular")
        assert typed.response is not None
        assert "## Build #1 patterns" in displayed_text(typed.response.message)
        chosen = await author.select(typed.response.message, ["0"])
        assert chosen.followups
        assert any("Added Regular to build #1." in line for line in displayed_text(chosen.followups[-1].message))
        assert any("Regular" in line for line in displayed_text(editor.message))
