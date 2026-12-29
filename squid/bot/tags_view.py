"""The tag library: browse tags by kind and group, propose tags, and review proposals and unmatched names.

Tags are put on a build from the build's own editor, not here.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal, Self, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.edit_controller import EditController
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.lookup import pick
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.actors import Actor
from squid.core.builds.application.tag_review import UnofficialName
from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.domain.tags import UnofficialKind
from squid.core.builds.errors import AliasAlreadyAddedError
from squid.core.concurrency import task_group
from squid.core.edits.domain import EditTarget
from squid.core.permissions.domain.catalogue import (
    RESTRICTION_ALIAS_CREATE,
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_ARCHIVE,
    TAG_PROPOSAL_LIST,
    TAG_PROPOSAL_REJECT,
)
from squid.core.search.application.parser import tag_filter
from squid.core.suggestions.domain import Suggestion
from squid.core.tags.application.edits import (
    ALIAS_EDIT,
    MODERATION_EDIT,
    PROPOSAL_EDIT,
    AliasValues,
    ModerationValues,
    ProposalValues,
)
from squid.core.tags.application.services import TagProposal
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.core.versions.domain import Edition
from squid.core.vocabulary import PATTERN_GROUPS, RESTRICTION_TYPES
from squid_i18n import NUMBER, Text, inline_code, md_tr, timestamp_text
from squid_ui.ext.discord import ActionEvent, PressEvent, Request, ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()

type _Context = Request[Any, RedstoneSquid]
type _Node = ui.LayoutNode[ComponentsV2Target, _Context]
type _Browser[ItemT] = widgets.Browser[ItemT, ComponentsV2Target, _Context]
type _Tab = widgets.Tab[ComponentsV2Target, _Context]


@dataclass(frozen=True, slots=True)
class TagLibrary:
    """Everything the screen lists. The review queues are `None` for viewers who cannot review."""

    published: Mapping[TagSemanticKind, Mapping[str, tuple[TagDefinition, ...]]]
    """Tags in rules order, by kind and then by the group they are listed under."""
    proposals: tuple[TagProposal, ...] | None
    unofficial: tuple[UnofficialName, ...] | None


class TagsScreen(Screen[None, Any, RedstoneSquid]):
    """The tag library, with a Review tab for staff whose grants allow it.

    Published tags sit under a tab per kind and a subtab per group, so each list usually
    fits one page.
    """

    policy = ResponseSpec(nav=ui.nav.jump, timeout=300, session=SessionSpec("tags"))
    _actor_account_id: int | None = ui.state(None)

    def __init__(
        self,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        *,
        actor_account_id: int | None,
        grants: Grants,
    ) -> None:
        self.edits = EditController(client, actor, self.library.reload)
        self._actor_account_id = actor_account_id
        self.grants = grants
        self.confirmation = Confirmation(grants)
        self.navigation = widgets.Navigation()
        self._published = {
            (kind, group): self._tag_list(kind, group) for kind, groups in _GROUPS.items() for group in groups
        }
        self._groups = {kind: widgets.Tabs(partial(self._group_tabs, kind), key=f"{kind}-tabs") for kind in _KINDS}
        self._proposals: _Browser[TagProposal] = widgets.Browser(
            lambda: self.library.latest_value.proposals or (),
            key="tag-proposals",
            identity=lambda proposal: str(proposal.definition.id),
            label=lambda proposal: proposal.definition.display_name,
            summary=_proposal_row,
            detail=self._proposal_detail,
            pagination=ui.pages.auto(size=15),
            empty=tr(t"tags-no-proposals-awaiting-review = No tag proposals are awaiting review."),
        )
        self._unofficial: _Browser[UnofficialName] = widgets.Browser(
            lambda: self.library.latest_value.unofficial or (),
            key="unofficial-tags",
            identity=lambda item: f"{item.kind}:{item.name}",
            label=lambda item: item.name,
            summary=_unofficial_summary,
            detail=self._unofficial_detail,
            pagination=ui.pages.auto(size=15),
            empty=tr(t"bot-tags-view-unofficial-empty = Every build tag name matches an official tag."),
        )
        self._review = widgets.Tabs(
            (
                widgets.Tab("proposals", tr(t"bot-tags-view-proposals = Proposals"), self._proposals),
                widgets.Tab("unofficial", tr(t"bot-tags-view-unofficial = Unmatched names"), self._unofficial),
            ),
            key="review-tabs",
        )
        self._tabs = widgets.Tabs(self._kind_tabs, key="tags-tabs")

    @router.route("/tags")
    @classmethod
    async def open(cls, request: AppRequest) -> Self:
        """Open the library, with the review tabs the opener's grants allow."""
        actor = await request.client.actors.resolve(request)
        return cls(
            request.client,
            partial(request.client.actors.resolve, request, refresh=True),
            actor_account_id=actor.account_id,
            grants=await Grants.load(
                request,
                TAG_PROPOSAL_LIST,
                TAG_PROPOSAL_APPROVE,
                TAG_PROPOSAL_REJECT,
                TAG_PROPOSAL_ARCHIVE,
                RESTRICTION_ALIAS_CREATE,
            ),
        )

    @ui.resource
    async def library(self) -> TagLibrary:
        application = await self.edits.application()
        reviews = TAG_PROPOSAL_LIST in self.grants
        async with task_group() as tasks:
            published = tasks.start_soon(application.tags.public_definitions)
            proposals = (
                tasks.start_soon(application.tags.list_proposals, TagModerationStatus.PENDING) if reviews else None
            )
            unofficial = (
                tasks.start_soon(application.tag_review.names)
                if reviews and TAG_PROPOSAL_APPROVE in self.grants
                else None
            )
        groups: dict[TagSemanticKind, dict[str, list[TagDefinition]]] = {kind: {} for kind in _KINDS}
        for tag in sorted(published.return_value, key=lambda tag: tag.rules_order):
            groups[tag.semantic_kind].setdefault(_group_key(tag), []).append(tag)
        return TagLibrary(
            {kind: {group: tuple(tags) for group, tags in listed.items()} for kind, listed in groups.items()},
            None if proposals is None else tuple(proposals.return_value),
            None if unofficial is None else tuple(unofficial.return_value),
        )

    def _tag_list(self, kind: TagSemanticKind, group: str) -> _Browser[TagDefinition]:
        return widgets.Browser(
            lambda: self.library.latest_value.published[kind].get(group, ()),
            key=f"tags-{kind}-{group}",
            identity=lambda tag: str(tag.id),
            label=lambda tag: tag.display_name,
            summary=_tag_row,
            detail=self._tag_detail,
            pagination=ui.pages.auto(size=15),
            empty=tr(t"bot-tags-view-empty = No tags of this kind are published yet."),
        )

    def _kind_tabs(self) -> list[_Tab]:
        tabs: list[_Tab] = [
            widgets.Tab(str(kind), label, partial(self._kind_content, kind)) for kind, label in _KINDS.items()
        ]
        library = self.library.latest_value
        if library.proposals is not None:
            review = self._proposals if library.unofficial is None else self._review
            tabs.append(widgets.Tab("review", tr(t"bot-tags-view-review = Review"), review))
        return tabs

    def _listed_groups(self, kind: TagSemanticKind) -> tuple[str, ...]:
        """The groups with tags, or one empty group to say that there are none."""
        return tuple(self.library.latest_value.published[kind]) or (next(iter(_GROUPS[kind])),)

    def _group_tabs(self, kind: TagSemanticKind) -> list[_Tab]:
        return [
            widgets.Tab(group, _GROUPS[kind][group], self._published[kind, group])
            for group in self._listed_groups(kind)
        ]

    def _kind_content(self, kind: TagSemanticKind) -> _Node:
        """Show a kind's only group without a subtab."""
        groups = self._listed_groups(kind)
        return self._published[kind, groups[0]] if len(groups) == 1 else self._groups[kind]

    @override
    def render(self) -> ScreenFrame[_Context]:
        ui.provide(widgets.navigation.current, self.navigation)
        return ScreenFrame(
            title=tr(t"tags-workspace-heading = Tags"),
            intro=md_tr(
                t"tags-workspace-help = Restrictions and patterns are official. Community tags describe a build. "
                t"To add or create tags, open a build and choose **Edit**."
            ),
            body=self.library.render(lambda _: self._tabs),
            interrupt=self.confirmation.pending,
            actions=(self._propose_control(),),
        )

    def _propose_control(self) -> ui.semantic.FormTrigger[_Context]:
        label = tr(t"bot-tags-view-propose-tag = Request measurement")
        return ui.form_trigger(label, _ProposalForm().spec(), key="propose", on_submit=self._propose)

    def _tag_detail(self, tag: TagDefinition) -> tuple[_Node, ...]:
        aliases = ", ".join(tag.alias_names)
        broader = ", ".join(broader.display_name for broader in tag.broader_tags)
        value = _VALUE_TYPES.get(tag.value_type)
        body: list[_Node] = []
        if tag.description:
            body.append(ui.paragraph(tag.description))
        body.append(
            ui.fields(
                ui.field(tr(t"bot-tags-view-builds = Builds"), str(tag.build_count)),
                bool(aliases)
                and ui.field(
                    tr(t"bot-tags-view-aliases = Also called"),
                    aliases,
                    fallbacks=(truncate_display_text(aliases, 500),),
                ),
                bool(broader) and ui.field(tr(t"bot-tags-view-broader = Broader tags"), broader),
                tag.edition is not None and ui.field(tr(t"bot-version-tracking-edition = Edition"), tag.edition),
                value is not None and ui.field(tr(t"bot-tags-view-value = Value"), value),
                ui.field(
                    tr(t"bot-tags-view-search = Search"),
                    inline_code(tag_filter(tag.semantic_kind, tag.authority, tag.display_name)),
                ),
            )
        )
        can_alias = tag.semantic_kind is TagSemanticKind.RESTRICTION and RESTRICTION_ALIAS_CREATE in self.grants
        can_archive = tag.authority is TagAuthority.USER and TAG_PROPOSAL_ARCHIVE in self.grants
        return (
            ui.section(*body, title=ui.heading(tag.display_name, level=3)),
            ui.actions(
                ui.action(
                    tr(t"bot-tags-view-show-builds = Show builds"),
                    BuildBrowseScreen.open_tag_builds.bind(tag_id=tag.id),
                    key="tag-builds",
                ),
                can_alias
                and ui.form_trigger(
                    tr(t"bot-tags-view-add-alias = Add alias"),
                    ui.forms.FormSpec[_Context](
                        tag.display_name,
                        (
                            ui.forms.TextField(
                                key="alias", label=tr(t"bot-tags-view-new-alias = New alias"), maximum=100
                            ),
                        ),
                    ),
                    key="tag-alias",
                    on_submit=partial(self._add_alias, tag),
                ),
                tag.is_community
                and self._actor_account_id is not None
                and (tag.created_by_account_id == self._actor_account_id or TAG_PROPOSAL_APPROVE in self.grants)
                and ui.form_trigger(
                    tr(t"community-clarify = Edit definition"),
                    ui.forms.FormSpec[_Context](
                        tag.display_name[:45],
                        (
                            *(
                                (
                                    ui.forms.TextField(
                                        key="name",
                                        label=tr(t"community-name = Tag name"),
                                        default=tag.display_name,
                                        maximum=80,
                                    ),
                                )
                                if TAG_PROPOSAL_APPROVE in self.grants
                                else ()
                            ),
                            ui.forms.TextField(
                                key="description",
                                label=tr(t"community-usage = When should this tag be used?"),
                                default=tag.description or "",
                                maximum=300,
                            ),
                        ),
                    ),
                    key="tag-meaning",
                    on_submit=partial(self._revise, tag),
                ),
                can_archive and self._moderation_action(tag, "archive"),
                key="tag-actions",
                overflow="menu",
            ),
        )

    def _proposal_detail(self, proposal: TagProposal) -> tuple[_Node, ...]:
        tag = proposal.definition
        value = _VALUE_TYPES.get(tag.value_type)
        return (
            ui.section(
                ui.paragraph(_proposed_by(proposal)),
                ui.fields(
                    tag.edition is not None and ui.field(tr(t"bot-version-tracking-edition = Edition"), tag.edition),
                    value is not None and ui.field(tr(t"bot-tags-view-value = Value"), value),
                    ui.field(tr(t"bot-tags-view-query-field = Query field"), tag.query_name or "—"),
                ),
                title=ui.heading(tag.display_name, level=3),
            ),
            ui.actions(
                TAG_PROPOSAL_APPROVE in self.grants and self._moderation_action(tag, "approve"),
                TAG_PROPOSAL_REJECT in self.grants and self._moderation_action(tag, "reject"),
                key="proposal-actions",
                overflow="menu",
            ),
        )

    def _moderation_action(self, tag: TagDefinition, action: _Moderation) -> ui.semantic.Action[_Context]:
        return ui.action(
            _action_label(action),
            lambda _event: self._request_moderation(tag, action),
            key=action,
            tone=ui.Tone.SUCCESS if action == "approve" else ui.Tone.DANGER,
        )

    def _unofficial_detail(
        self, item: UnofficialName
    ) -> ui.LayoutNode[ComponentsV2Target, Request[Any, RedstoneSquid]]:
        count = item.builds
        return ui.section(
            ui.paragraph(
                tr(
                    t"bot-tags-view-unofficial-help = Map this name to an official tag to give its {count} builds "
                    t"that tag instead. Each build gets an edit in its history."
                )
            ),
            ui.actions(
                ui.action(
                    tr(t"bot-tags-view-map-unofficial = Map to official tag…"),
                    partial(self._choose_mapping, item),
                    key="map-unofficial",
                ),
                TAG_PROPOSAL_REJECT in self.grants
                and ui.action(
                    tr(t"bot-tags-view-drop-unofficial = Remove from builds"),
                    lambda _event: self._request_drop(item),
                    key="drop-unofficial",
                    tone=ui.Tone.DANGER,
                ),
                key="unofficial-actions",
                overflow="menu",
            ),
        )

    async def _choose_mapping(self, item: UnofficialName, event: PressEvent[RedstoneSquid]) -> None:
        count = item.builds
        await pick(
            event,
            _UNOFFICIAL_SOURCES[item.kind],
            tr(t"bot-tags-view-choose-official-tag = Choose the official tag"),
            partial(self._map_unofficial, item),
            confirm=tr(t"bot-tags-view-confirm-mapping = Map {count} builds to this tag"),
        )

    async def _map_unofficial(self, item: UnofficialName, event: ui.ActionEventView, tag: Suggestion) -> None:
        if not await self.grants.confirm(event, TAG_PROPOSAL_APPROVE):
            return
        result = await (await self.edits.application()).tag_review.map(item.kind, item.name, tag.value)
        name, tag_name, mapped, failed = item.name, tag.label, len(result.mapped), len(result.failed)
        await self.edits.refresh()
        if failed:
            builds = ", ".join(f"#{build_id}" for build_id in result.failed[:10])
            await event.notice(
                md_tr(
                    t"bot-tags-view-mapped-partly = Mapped **{name}** to **{tag_name}** on {mapped} builds. "
                    t"{failed} could not take the tag, such as an edition conflict: {builds}"
                )
            )
        else:
            await event.notice(md_tr(t"bot-tags-view-mapped = Mapped **{name}** to **{tag_name}** on {mapped} builds."))

    async def _request_drop(self, item: UnofficialName) -> None:
        name, count = item.name, item.builds
        self.confirmation.ask(
            tr(t"bot-tags-view-confirm-drop-title = Remove unmatched name"),
            md_tr(
                t"""
                bot-tags-view-confirm-drop = {{ {NUMBER(count)} ->
                    [one] Remove **{name}** from {NUMBER(count)} build?
                   *[other] Remove **{name}** from {NUMBER(count)} builds?
                }}
                """
            ),
            confirm=tr(t"bot-tags-view-drop-unofficial = Remove from builds"),
            on_confirm=partial(self._drop_unofficial, item),
            note=tr(t"bot-tags-view-confirm-drop-note = Each build gets an edit in its history."),
            requires=(TAG_PROPOSAL_REJECT,),
            key="drop-unofficial-name",
        )

    async def _drop_unofficial(self, item: UnofficialName, event: ActionEvent[RedstoneSquid]) -> None:
        result = await (await self.edits.application()).tag_review.drop(item.kind, item.name)
        await self.edits.refresh()
        name, removed, failed = item.name, len(result.mapped), len(result.failed)
        if failed:
            builds = ", ".join(f"#{build_id}" for build_id in result.failed[:10])
            await event.notice(
                md_tr(
                    t"bot-tags-view-dropped-partly = Removed **{name}** from {removed} builds. "
                    t"{failed} could not change: {builds}"
                )
            )
        else:
            await event.notice(md_tr(t"bot-tags-view-dropped = Removed **{name}** from {removed} builds."))

    @requires_grant(RESTRICTION_ALIAS_CREATE)
    async def _add_alias[ContextT](self, tag: TagDefinition, event: ui.SubmitEvent[ContextT]) -> None:
        try:
            await self.edits.bind(ALIAS_EDIT, EditTarget.tag(tag.id), tag.revision).save(
                AliasValues(alias=str(event.values["alias"])).edit_values(),
                tr(t"tags-history-alias = Add restriction alias"),
            )
        except AliasAlreadyAddedError:
            await event.notice(tr(t"tags-alias-already-exists = That alias is already on this restriction."))
            return

    async def _revise[ContextT](self, tag: TagDefinition, event: ui.SubmitEvent[ContextT]) -> None:
        change = CommunityTag(
            " ".join(str(event.values.get("name") or tag.display_name).split()),
            str(event.values["description"]).strip(),
        )
        await (await self.edits.application()).tag_review.revise_community(tag.id, tag.revision, change)
        await self.edits.refresh()

    async def _propose(self, event: ui.SubmitEvent[_Context]) -> None:
        self._actor_account_id = await ensure_account(event.context)
        form = _ProposalForm.from_submission(event)
        tag_id = await (await self.edits.application()).tags.reserve_identity()
        await self.edits.bind(PROPOSAL_EDIT, EditTarget.tag(tag_id), 0).save(
            ProposalValues.request(
                form.name, form.value_type, edition=form.edition, query_name=form.query_name
            ).edit_values(),
            tr(t"tags-history-proposal = Request measurement"),
        )
        await event.notice(
            md_tr(
                t"bot-tags-view-tag-is-awaiting-staff-approval = Measurement #{tag_id!s} is awaiting staff approval.",
            )
        )

    async def _request_moderation(self, tag: TagDefinition, action: _Moderation) -> None:
        tag_name = tag.display_name
        self.confirmation.ask(
            tr(t"bot-tags-view-confirm-tag-moderation = Confirm tag moderation"),
            md_tr(t"""
            bot-tags-view-confirm-action = {{ {action} ->
                [approve] Approve **{tag_name}**?
                [reject] Reject **{tag_name}**?
               *[archive] Archive **{tag_name}**?
            }}
            """),
            confirm=_action_label(action),
            on_confirm=partial(self._moderate, tag, action),
            note=tr(
                t"tags-public-catalogue-warning = This changes the public tag catalogue and cannot be undone here."
            ),
            requires=(_MODERATION_GRANTS[action],),
            tone=ui.Tone.SUCCESS if action == "approve" else ui.Tone.DANGER,
            key="tag-moderation",
        )

    async def _moderate(self, tag: TagDefinition, action: _Moderation, _event: ActionEvent[RedstoneSquid]) -> None:
        status = {
            "approve": TagModerationStatus.APPROVED,
            "reject": TagModerationStatus.REJECTED,
            "archive": TagModerationStatus.ARCHIVED,
        }[action]
        if status is TagModerationStatus.APPROVED:
            # Final, so it skips the undo history; approving also tags the builds naming it.
            await (await self.edits.application()).tag_review.approve_proposal(tag.id, tag.revision)
            await self.edits.refresh()
        else:
            await self.edits.bind(MODERATION_EDIT, EditTarget.tag(tag.id), tag.revision).save(
                ModerationValues(status=status).edit_values(),
                _action_label(action),
            )


type _Moderation = Literal["approve", "reject", "archive"]

_MODERATION_GRANTS = {
    "approve": TAG_PROPOSAL_APPROVE,
    "reject": TAG_PROPOSAL_REJECT,
    "archive": TAG_PROPOSAL_ARCHIVE,
}
_UNOFFICIAL_SOURCES: dict[UnofficialKind, str] = {
    "restriction": "approved_restrictions",
    "pattern": "approved_patterns",
    "showcase": "approved_showcase_tags",
}
_KINDS = {
    TagSemanticKind.RESTRICTION: tr(t"bot-tags-view-restrictions = Restrictions"),
    TagSemanticKind.PATTERN: tr(t"bot-tags-view-patterns = Patterns"),
    TagSemanticKind.SHOWCASE: tr(t"bot-tags-view-showcase = Community tags"),
}
_OTHER = "other"
_OTHER_LABEL = tr(t"bot-tags-view-group-other = Other")
_GROUPS: dict[TagSemanticKind, dict[str, Text]] = {
    TagSemanticKind.RESTRICTION: {**RESTRICTION_TYPES, _OTHER: _OTHER_LABEL},
    TagSemanticKind.PATTERN: {**{str(group): label for group, label in PATTERN_GROUPS.items()}, _OTHER: _OTHER_LABEL},
    TagSemanticKind.SHOWCASE: {
        "labels": tr(t"build-community-tags = Community tags"),
        "measurements": tr(t"build-measurements = Measurements"),
    },
}
_VALUE_TYPES = {
    TagValueType.NUMERIC: tr(t"bot-tags-view-value-numeric = A number"),
    TagValueType.TEXT: tr(t"bot-tags-view-value-text = Text"),
    TagValueType.BOOLEAN: tr(t"bot-tags-view-value-boolean = Yes or no"),
}


def _group_key(tag: TagDefinition) -> str:
    """The key in `_GROUPS` that a tag is listed under."""
    if tag.semantic_kind == TagSemanticKind.SHOWCASE:
        return "measurements" if tag.value_type != TagValueType.NONE else "labels"
    group = tag.pattern_group if tag.semantic_kind == TagSemanticKind.PATTERN else tag.restriction_type
    return str(group) if group is not None and str(group) in _GROUPS[tag.semantic_kind] else _OTHER


def _tag_row(tag: TagDefinition) -> Text:
    name, count = tag.display_name, tag.build_count
    return md_tr(
        t"""
        bot-tags-view-row = **{name}** · {{ {count} ->
            [0] no builds
            [one] 1 build
           *[other] {count} builds
        }}
        """
    )


def _proposed_by(proposal: TagProposal) -> Text:
    proposer = proposal.proposer.name if proposal.proposer is not None else None
    when = timestamp_text(proposal.definition.created_at.to_stdlib(), style="R")
    if proposer is None:
        return tr(t"bot-tags-view-proposed = Proposed {when}")
    return tr(t"bot-tags-view-proposed-by = Proposed by {proposer} {when}")


def _proposal_row(proposal: TagProposal) -> Text:
    name, proposed = proposal.definition.display_name, _proposed_by(proposal)
    return md_tr(t"bot-tags-view-proposal-row = **{name}** · {proposed}")


def _unofficial_summary(item: UnofficialName) -> Text:
    name, kind, count = item.name, item.kind, item.builds
    return md_tr(
        t"""
        bot-tags-view-unofficial-row = **{name}** · {{ {kind} ->
            [restriction] Restriction
            [pattern] Pattern
           *[showcase] Community tag
        }} · {{ {count} ->
            [one] 1 build
           *[other] {count} builds
        }}
        """
    )


def _action_label(action: _Moderation) -> ui.TextLike:
    return {
        "approve": tr(t"bot-tags-view-approve = Approve"),
        "reject": tr(t"bot-tags-view-reject = Reject"),
        "archive": tr(t"bot-tags-view-archive = Archive"),
    }[action]


class _ProposalForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"bot-tags-view-propose-showcase-tag = Request measurement")

    name = ui.forms.TextField(label=tr(t"bot-tags-view-display-name = Display name"), maximum=80)
    value_type = ui.forms.ChoiceField(
        label=tr(t"bot-tags-view-value-type = Value type"),
        default=TagValueType.NUMERIC,
        options=tuple(ui.forms.ChoiceOption(kind.value, label, kind) for kind, label in _VALUE_TYPES.items()),
    )
    edition = ui.forms.ChoiceField[Edition | None, Literal[False]](
        required=False,
        label=tr(t"bot-version-tracking-edition = Edition"),
        options=(
            ui.forms.ChoiceOption("all", tr(t"tags-all-editions = All editions"), None),
            ui.forms.ChoiceOption("java", "Java", "Java"),
            ui.forms.ChoiceOption("bedrock", "Bedrock", "Bedrock"),
        ),
        default=None,
    )
    query_name = ui.forms.TextField(
        label=tr(t"bot-tags-view-query-field-override = Advanced: query field"),
        description=tr(
            t"bot-tags-view-query-field-help = Used in search expressions. Leave empty to derive it from the name."
        ),
        required=False,
        maximum=64,
    )
