"""Add catalogue choices and credits to an open editor through /add."""

from typing import override

from squid.core.accounts.domain import PrivacyNoticeReceipt
from squid.core.actors import Actor
from squid.core.builds.application import BuildService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.form import ChoiceOption, FormManifest, build_edit_manifest
from squid.core.builds.models import Build, Door
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.domain import CheckMode, Decision, PermissionCheck, PermissionNode, Reason
from squid.core.permissions.domain.models import RolePermissionSubject
from squid.core.submissions.application import FormOptionSet, SubmissionFormService
from squid.core.suggestions.application import SuggestionRegistry, SuggestionService, SuggestionSource
from squid.core.suggestions.domain import SourceKind
from squid.core.suggestions.infrastructure.providers.static import StaticProvider
from squid.core.tags.application import TagService
from squid.core.tags.domain import TagAuthority, TagSemanticKind
from squid.core.tags.models import TagDefinition
from tests.e2e.discord.environment import command_environment, displayed_text
from tests.support.accounts import FakeAccountRepository, InMemoryAccountService
from tests.support.build_editor import InMemoryStagedEdits
from tests.support.database import TEST_WORKER
from tests.support.services import bot_application
from tests.support.tags import official_tag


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
        patterns = (ChoiceOption("full_lamp", "Full Lamp"), ChoiceOption("regular", "Regular"))
        return FormOptionSet(source, category, 1, patterns if source == "approved_patterns" else ())


class Tags(TagService):
    def __init__(self) -> None:
        pass

    @override
    async def public_definitions(
        self,
        *,
        kind: TagSemanticKind | None = None,
        authority: TagAuthority | None = None,
        q: str = "",
        include_families: bool = False,
    ) -> list[TagDefinition]:
        return [official_tag("Full Lamp", "pattern"), official_tag("Regular", "pattern")]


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


async def test_add_puts_patterns_and_credits_in_the_open_editor() -> None:
    accounts = FakeAccountRepository()
    creators = SuggestionSource(
        id="creators", provider=StaticProvider.labelled([("alice", "Alice")]), kind=SourceKind.ENUMERABLE
    )
    profiles = SuggestionSource(id="creator_profiles", provider=StaticProvider.labelled([]), kind=SourceKind.ENUMERABLE)
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        builds=OneBuild(Door(id=1, submission_status=BuildStatus.PENDING, submitter_account_id=7)),
        staged_build_edits=InMemoryStagedEdits(),
        submission_forms=EditForms(),
        permissions=Allowed(),
        tags=Tags(),
        suggestions=SuggestionService(SuggestionRegistry.of((creators, profiles)), actor=TEST_WORKER.effective),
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

        choices = await author.autocomplete(channel, "add", "value", "lamp")
        assert choices[0]["name"].startswith("Full Lamp (")
        assert choices[0]["name"].endswith(" → Build #1")
        picked = await author.slash(channel, "add", value=choices[0]["value"])
        assert picked.response is not None
        assert "Added Full Lamp to Build #1." in displayed_text(picked.response.message)

        typed = await author.slash(channel, "add", value="Alice")
        assert typed.response is not None
        assert "Added Alice to Build #1." in displayed_text(typed.response.message)

        several = await author.slash(channel, "add", value="regular")
        assert several.response is not None
        assert "## Build #1" in displayed_text(several.response.message)
        chosen = await author.select(several.response.message, ["0"])
        assert chosen.followups
        assert "Added Regular to Build #1." in displayed_text(chosen.followups[-1].message)
        # The editor's card shows the staged pattern; Regular never appears in a title.
        assert any("Full Lamp" in line for line in displayed_text(editor.message))
        assert any("Alice" in line for line in displayed_text(editor.message))
