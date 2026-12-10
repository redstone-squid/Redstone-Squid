"""The tag library workspace: browsing, proposals, moderation, and restriction aliases."""

from collections.abc import Sequence
from typing import Any, cast, override
from unittest.mock import AsyncMock

import squid_ui as sl
from squid.bot.admin_cog import Admin
from squid.bot.tags_view import TagsScreen
from squid.core.actors import UserActor
from squid.core.builds.application.restrictions import RestrictionService
from squid.core.builds.application.unofficial_tags import (
    MappingResult,
    UnofficialKind,
    UnofficialName,
    UnofficialTagMapping,
)
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import (
    EditCommand,
    EditOutcome,
    EditReceipt,
    EditResult,
    Revision,
)
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import (
    RESTRICTION_ALIAS_CREATE,
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_LIST,
)
from squid.core.suggestions.domain import Suggestion
from squid.core.tags.application import TagService
from squid.core.tags.application.edits import (
    ALIAS_EDIT,
    MODERATION_EDIT,
    PROPOSAL_EDIT,
    AliasValues,
    ModerationValues,
    ProposalValues,
    tag_target,
)
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid_reactivity import transaction
from squid_ui.testing import RecordingResponder, labels, press_event, submit_event
from tests.support.acting import ActorBound
from tests.support.discord import FakeClient
from tests.support.edits import bound_revisions
from tests.support.grants import grants
from tests.support.services import bot_application


def tag(tag_id: int, name: str, *, pending: bool = False) -> TagDefinition:
    return TagDefinition(
        id=tag_id,
        stable_key=f"tag-{tag_id}",
        display_name=name,
        authority=TagAuthority.USER,
        semantic_kind=TagSemanticKind.SHOWCASE,
        value_type=TagValueType.NONE,
        moderation_status=TagModerationStatus.PENDING if pending else TagModerationStatus.APPROVED,
    )


class FakeTagService(TagService):
    def __init__(self) -> None:
        self.published = tag(1, "Compact")
        self.proposal = tag(2, "Reliable", pending=True)
        self.public_reads = 0
        self.proposals: list[tuple[str, TagValueType, str | None, str | None, int]] = []
        self.approvals: list[int] = []

    @override
    async def public_definitions(
        self, *, kind: TagSemanticKind | None = None, authority: TagAuthority | None = None, q: str = ""
    ) -> Sequence[TagDefinition]:
        self.public_reads += 1
        return (self.published,)

    @override
    async def pending(self) -> Sequence[TagDefinition]:
        return (self.proposal,)

    @override
    async def reserve_identity(self) -> int:
        return self.proposal.id


class TagEditRecorder(ActorBound, EditRunner):
    def __init__(self, tags: FakeTagService, restrictions: FakeRestrictionService) -> None:
        self.tags = tags
        self.restrictions = restrictions

    @override
    async def execute(self, command: EditCommand) -> EditResult:
        actor = self.acting_actor()
        if command.kind == ALIAS_EDIT:
            values = AliasValues.model_validate_json(command.values.encoded)
            item = ("locational", values.alias)
            before = AliasValues(alias=values.alias, present=item in self.restrictions.aliases).edit_values()
            if values.present:
                self.restrictions.aliases.append(item)
            else:
                self.restrictions.aliases.remove(item)
            self.restrictions.revision += 1
            revision = self.restrictions.revision
        elif command.kind == PROPOSAL_EDIT:
            proposal = ProposalValues.model_validate_json(command.values.encoded)
            self.tags.proposals.append(
                (
                    proposal.display_name,
                    proposal.value_type,
                    proposal.query_name,
                    proposal.edition,
                    actor.require_account_id(),
                )
            )
            before = proposal.model_copy(update={"present": not proposal.present}).edit_values()
            self.tags.proposal.withdrawn = not proposal.present
            revision = bound_revisions(command)[0].value + 1
            self.tags.proposal.revision = revision
        else:
            assert command.kind == MODERATION_EDIT
            moderation = ModerationValues.model_validate_json(command.values.encoded)
            before = ModerationValues(status=self.tags.proposal.moderation_status).edit_values()
            self.tags.proposal.moderation_status = moderation.status
            self.tags.approvals.append(self.tags.proposal.id)
            revision = bound_revisions(command)[0].value + 1
            self.tags.proposal.revision = revision
        revisions = (Revision(bound_revisions(command)[0].target, revision),)
        receipt = EditReceipt(command, before, command.values, revisions, final=command.kind == MODERATION_EDIT)
        return EditResult(
            EditOutcome(
                command.operation_id,
                actor.key,
                command.fingerprint,
                revisions,
                changed=True,
                final=command.kind == MODERATION_EDIT,
            ),
            receipt,
        )


class FakeUnofficialTags(UnofficialTagMapping):
    def __init__(self) -> None:
        self.mapped: list[tuple[str, str, str]] = []

    @override
    async def names(self, *, limit: int = 100) -> Sequence[UnofficialName]:
        return (UnofficialName("restriction", "Hand-wired", 3),)

    @override
    async def map(self, kind: UnofficialKind, name: str, tag_key: str) -> MappingResult:
        self.mapped.append((kind, name, tag_key))
        return MappingResult(mapped=(1, 2), failed=(3,))


class FakeRestrictionService(RestrictionService):
    def __init__(self) -> None:
        self.aliases: list[tuple[str, str]] = []
        self.revision = 1

    @override
    async def alias_revision(self, restriction: str) -> Revision:
        return Revision(tag_target(1), self.revision)


ALIAS_REVISION = Revision(tag_target(1), 1)
"""The revision of the restriction an alias picker opened on."""


def form_event(**values: object) -> sl.SubmitEvent:
    return submit_event(values)


def notices(event: sl.ActionEvent) -> list[str]:
    return [text for text, _ in cast(RecordingResponder, event.responder).notices]


class TransitionEvent:
    def __init__(self, source: sl.ActionEvent) -> None:
        self.source = source


def make_screen(
    *,
    account_id: int | None = 7,
    capabilities: frozenset[PermissionNode] = frozenset(),
    allowed: bool = True,
    unofficial: FakeUnofficialTags | None = None,
) -> tuple[TagsScreen, FakeTagService, FakeRestrictionService]:
    tags = FakeTagService()
    restrictions = FakeRestrictionService()
    return (
        TagsScreen(
            FakeClient.serving(
                bot_application(
                    tags=tags,
                    restrictions=restrictions,
                    edits=TagEditRecorder(tags, restrictions),
                    unofficial_tags=unofficial or FakeUnofficialTags(),
                )
            ),
            AsyncMock(return_value=UserActor(account_id=account_id)),
            actor_account_id=account_id,
            grants=grants(*capabilities, current=allowed),
        ),
        tags,
        restrictions,
    )


async def test_tags_use_browsers_and_capability_aware_tabs() -> None:
    screen, _, _ = make_screen(
        capabilities=frozenset({TAG_PROPOSAL_LIST, TAG_PROPOSAL_APPROVE, RESTRICTION_ALIAS_CREATE})
    )

    await screen.on_load()

    assert screen._catalogue is not None
    assert screen._pending is not None
    assert screen._tabs is not None
    assert {"Catalogue", "Propose", "Moderation", "Unofficial names", "Restriction aliases"} <= set(
        labels(screen._tabs.render())
    )


async def test_mapping_an_unofficial_name_reports_builds_that_could_not_take_the_tag() -> None:
    unofficial = FakeUnofficialTags()
    screen, _, _ = make_screen(capabilities=frozenset({TAG_PROPOSAL_APPROVE}), unofficial=unofficial)
    await screen.on_load()
    event = press_event(responder=RecordingResponder())

    await screen._map_unofficial(UnofficialName("restriction", "Hand-wired", 3), event, Suggestion("wired", "Wired"))

    assert unofficial.mapped == [("restriction", "Hand-wired", "wired")]
    assert "#3" in notices(event)[0]


async def test_proposal_refreshes_the_service_backed_browsers() -> None:
    screen, tags, _ = make_screen()
    await screen.on_load()
    event = form_event(name="Reliable", value_type=TagValueType.NONE, edition="Bedrock", query_name=None)

    with transaction():
        await screen._propose(event)

    assert tags.proposals == [("Reliable", TagValueType.NONE, "reliable", "Bedrock", 7)]
    assert tags.public_reads == 2
    assert len(notices(event)) == 1


async def test_revoked_alias_permission_prevents_mutation() -> None:
    screen, _, restrictions = make_screen(
        capabilities=frozenset({RESTRICTION_ALIAS_CREATE}),
        allowed=False,
    )
    event = form_event(alias="location")

    await screen._add_selected_alias(ALIAS_REVISION, event)

    assert restrictions.aliases == []
    assert len(notices(event)) == 1


async def test_moderation_requires_a_decision_and_rechecks_permission() -> None:
    screen, tags, _ = make_screen(
        capabilities=frozenset({TAG_PROPOSAL_LIST, TAG_PROPOSAL_APPROVE}),
    )
    await screen.on_load()
    proposal = tag(2, "Reliable", pending=True)

    await screen._request_moderation(proposal, "approve")

    assert screen._pending_action == (proposal, "approve")
    assert screen._decision is not None
    source = form_event()
    transition = TransitionEvent(source)
    with transaction():
        await screen._decide(cast(Any, transition), "confirm")

    assert tags.approvals == [2]
    assert len(notices(source)) == 1
    assert screen._pending_action is None


def test_tags_are_one_app_only_workspace() -> None:
    cog = cast(Any, Admin)
    assert all(command.name != "tag" for command in cog.__cog_commands__)
    assert "tags" in {command.name for command in cog.__cog_app_commands__}


async def test_alias_history_rechecks_authority_and_reverses_membership() -> None:
    screen, _, restrictions = make_screen(capabilities=frozenset({RESTRICTION_ALIAS_CREATE}))
    await screen.on_load()
    with transaction():
        await screen._add_selected_alias(ALIAS_REVISION, form_event(alias="location"))
    assert restrictions.aliases == [("locational", "location")]
    assert await screen.edits.undo() is not None
    assert restrictions.aliases == []
    assert await screen.edits.redo() is not None
    assert restrictions.aliases == [("locational", "location")]


async def test_moderation_discards_only_history_for_its_tag() -> None:
    screen, tags, _ = make_screen(capabilities=frozenset({TAG_PROPOSAL_APPROVE, RESTRICTION_ALIAS_CREATE}))
    await screen.on_load()
    with transaction():
        await screen._add_selected_alias(ALIAS_REVISION, form_event(alias="location"))
        await screen._propose(form_event(name="Reliable", value_type=TagValueType.NONE, edition=None, query_name=None))
    assert len(screen.edits.undoable) == 2
    await screen._request_moderation(tags.proposal, "approve")
    with transaction():
        await screen._decide(cast(Any, TransitionEvent(form_event())), "confirm")
    assert len(screen.edits.undoable) == 1
    assert screen.edits.undoable[0].receipt.targets == frozenset({tag_target(1).identity})
