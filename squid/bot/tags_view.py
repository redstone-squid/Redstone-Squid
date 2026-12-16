"""The tag library workspace: browse tags, propose new ones, moderate proposals, and add restriction aliases.

Tags are put on a build from the build's own editor, not here.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, Literal, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.edit_controller import EditController
from squid.bot.lookup import pick
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.actors import Actor
from squid.core.builds.application.tag_review import UnofficialKind, UnofficialName
from squid.core.builds.errors import AliasAlreadyAddedError
from squid.core.edits.domain import Revision
from squid.core.permissions.domain.catalogue import (
    RESTRICTION_ALIAS_CREATE,
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_ARCHIVE,
    TAG_PROPOSAL_LIST,
    TAG_PROPOSAL_REJECT,
)
from squid.core.suggestions.domain import Suggestion
from squid.core.tags.application.edits import (
    ALIAS_EDIT,
    MODERATION_EDIT,
    PROPOSAL_EDIT,
    AliasValues,
    ModerationValues,
    ProposalValues,
    tag_target,
)
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagValueType
from squid.core.tags.models import TagDefinition
from squid.core.versions.domain import Edition
from squid_i18n import Text, md_tr
from squid_ui.ext.discord import ActionEvent, PressEvent, Request, ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

type ModerationRequest = Callable[[TagDefinition, str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class _TagDetail(ui.StatelessComponent[ComponentsV2Target, Request[Any, RedstoneSquid]]):
    """Show the tag and any moderation actions available to this viewer."""

    tag: TagDefinition
    actions: tuple[str, ...]
    request: ModerationRequest

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request[Any, RedstoneSquid]], ...]:
        tag = self.tag
        fields = ui.fields(
            ui.field(tr(t"bot-tags-view-id = ID"), str(tag.id)),
            ui.field(tr(t"bot-tags-view-kind = Kind"), tag.semantic_kind.value),
            *((ui.field(tr(t"bot-version-tracking-edition = Edition"), tag.edition),) if tag.edition else ()),
            ui.field(tr(t"bot-tags-view-value = Value"), tag.value_type.value),
            ui.field(tr(t"bot-tags-view-query-field = Query field"), tag.query_name or "—"),
        )
        if not self.actions:
            return (fields,)
        return (
            fields,
            ui.actions(
                *(
                    ui.action(
                        _action_label(action),
                        lambda _event, selected=action: self.request(tag, selected),
                        key=action,
                        tone=ui.Tone.DANGER if action in {"reject", "archive"} else ui.Tone.SUCCESS,
                    )
                    for action in self.actions
                ),
                key="moderation-actions",
                overflow="menu",
            ),
        )


class TagsScreen(Screen[None, Any, RedstoneSquid]):
    """A tag workspace that ends when replaced or timed out."""

    _restriction: tuple[Suggestion, Revision] | None = ui.state(None)
    _catalogue: widgets.Browser[TagDefinition, ComponentsV2Target, Request[Any, RedstoneSquid]] | None = ui.state(
        default=None
    )
    _pending: widgets.Browser[TagDefinition, ComponentsV2Target, Request[Any, RedstoneSquid]] | None = ui.state(
        default=None
    )
    _tabs: widgets.ComponentDriver[widgets.TabsState, ComponentsV2Target, Request[Any, RedstoneSquid]] | None = (
        ui.state(default=None)
    )
    _decision: (
        widgets.ComponentDriver[widgets.DecisionState, ComponentsV2Target, Request[Any, RedstoneSquid]] | None
    ) = ui.state(default=None)
    _pending_action: tuple[TagDefinition, str] | None = ui.state(default=None)
    _unofficial: widgets.Browser[UnofficialName, ComponentsV2Target, Request[Any, RedstoneSquid]] | None = ui.state(
        default=None
    )

    policy = ResponseSpec(nav=ui.nav.jump, timeout=300, session=SessionSpec("tags"))

    def __init__(
        self,
        client: RedstoneSquid,
        actor: Callable[[], Awaitable[Actor]],
        *,
        actor_account_id: int | None,
        grants: Grants,
    ) -> None:
        self.edits = EditController(client, actor, self._refresh)
        self._actor_account_id = actor_account_id
        self.grants = grants

    @override
    async def on_load(self) -> None:
        await self._refresh()

    async def _refresh(self) -> None:
        application = await self.edits.application()
        if self._restriction is not None:
            item, _ = self._restriction
            self._restriction = (item, await application.restrictions.alias_revision(item.value))
        definitions = tuple(await application.tags.public_definitions())
        self._catalogue = widgets.Browser(
            ui.sources.ListSource(definitions),
            key="tag-catalogue",
            identity=lambda tag: str(tag.id),
            label=lambda tag: tag.display_name,
            summary=_tag_summary,
            detail=self._tag_detail,
            pagination=ui.pages.auto(size=15),
            title=tr(t"bot-tags-view-published-build-tags = Published build tags"),
            empty=tr(t"bot-tags-view-no-public-build-tags-are-available = No public build tags are available."),
        )
        if TAG_PROPOSAL_LIST in self.grants:
            pending = tuple(await application.tags.pending())
            actions = tuple(
                action
                for action, node in (
                    ("approve", TAG_PROPOSAL_APPROVE),
                    ("reject", TAG_PROPOSAL_REJECT),
                )
                if node in self.grants
            )
            self._pending = widgets.Browser(
                ui.sources.ListSource(pending),
                key="pending-tags",
                identity=lambda tag: str(tag.id),
                label=lambda tag: tag.display_name,
                summary=_tag_summary,
                detail=lambda tag: _TagDetail(tag, actions, self._request_moderation),
                pagination=ui.pages.auto(size=15),
                title=tr(t"bot-tags-view-tag-proposals-awaiting-review = Tag proposals awaiting review"),
                empty=tr(t"tags-no-proposals-awaiting-review = No tag proposals are awaiting review."),
            )
        if TAG_PROPOSAL_APPROVE in self.grants:
            names = tuple(await application.tag_review.names())
            self._unofficial = widgets.Browser(
                ui.sources.ListSource(names),
                key="unofficial-tags",
                identity=lambda item: f"{item.kind}:{item.name}",
                label=lambda item: item.name,
                summary=_unofficial_summary,
                detail=self._unofficial_detail,
                pagination=ui.pages.auto(size=15),
                title=tr(t"bot-tags-view-unofficial-title = Names that match no official tag"),
                empty=tr(t"bot-tags-view-unofficial-empty = Every build tag name matches an official tag."),
            )
        self._build_tabs()

    def _build_tabs(self) -> None:
        assert self._catalogue is not None
        tabs = [widgets.Tab("catalogue", tr(t"bot-tags-view-catalogue = Catalogue"), self._catalogue)]
        tabs.append(widgets.Tab("contribute", tr(t"bot-tags-view-propose = Propose"), self._contribution_nodes()))
        if self._pending is not None:
            tabs.append(widgets.Tab("moderation", tr(t"bot-tags-view-moderation = Moderation"), self._pending))
        if self._unofficial is not None:
            tabs.append(widgets.Tab("unofficial", tr(t"bot-tags-view-unofficial = Unofficial names"), self._unofficial))
        if RESTRICTION_ALIAS_CREATE in self.grants:
            tabs.append(
                widgets.Tab(
                    "aliases", tr(t"bot-tags-view-restriction-aliases = Restriction aliases"), self._alias_nodes()
                )
            )
        self._tabs = widgets.Tabs(
            tabs,
            key="tag-tabs",
            initial_state=None if self._tabs is None else self._tabs.machine_state,
        )

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request[Any, RedstoneSquid]], ...]:
        if self._pending_action is not None and self._decision is not None:
            tag, action = self._pending_action
            tag_name = tag.display_name
            return (
                ui.section(
                    ui.paragraph(
                        md_tr(t"""
                        bot-tags-view-confirm-action = {{ {action} ->
                            [approve] Approve **{tag_name}**?
                            [reject] Reject **{tag_name}**?
                           *[archive] Archive **{tag_name}**?
                        }}
                        """)
                    ),
                    title=ui.heading(tr(t"bot-tags-view-confirm-tag-moderation = Confirm tag moderation")),
                ),
                self._decision,
            )
        if self._tabs is None:
            return (ui.status(tr(t"bot-tags-view-loading-tags = Loading tags.")),)
        return (
            ui.section(
                ui.paragraph(
                    md_tr(
                        t"tags-workspace-help = Browse the tag library and propose new tags. "
                        t"To tag one of your builds, open the build and choose **Edit**."
                    )
                ),
                title=ui.heading(tr(t"tags-workspace-heading = Tags")),
            ),
            self._tabs,
            *self.edits.refresh_controls(),
        )

    def _contribution_nodes(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request[Any, RedstoneSquid]], ...]:
        if self._actor_account_id is None:
            account = self.mention("account")
            return (
                ui.note(
                    tr(
                        t"tags-link-account-instructions = Link and consent an account in {account} before proposing tags."
                    )
                ),
            )
        return (
            ui.actions(
                ui.form_trigger(
                    tr(t"bot-tags-view-propose-tag = Propose tag"),
                    self._proposal_form(),
                    key="propose",
                    on_submit=self._propose,
                ),
                key="contribution-forms",
                overflow="menu",
            ),
        )

    def _tag_detail(self, tag: TagDefinition) -> _TagDetail:
        can_archive = TAG_PROPOSAL_ARCHIVE in self.grants and tag.authority is TagAuthority.USER
        return _TagDetail(tag, ("archive",) if can_archive else (), self._request_moderation)

    @staticmethod
    def _proposal_form() -> ui.forms.FormSpec[Request[Any, Any]]:
        return _ProposalForm().spec()

    def _alias_nodes(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request[Any, RedstoneSquid]], ...]:
        nodes: list[ui.LayoutNode[ComponentsV2Target, Request[Any, RedstoneSquid]]] = [
            ui.actions(
                ui.action(
                    tr(t"tags-choose-restriction = Choose restriction"),
                    self._choose_restriction,
                    key="choose-restriction",
                ),
                key="restriction-actions",
                overflow="menu",
            )
        ]
        if self._restriction is not None:
            item, revision = self._restriction
            nodes.append(ui.note(item.label))
            nodes.append(
                ui.form_trigger(
                    tr(t"bot-tags-view-add-restriction-alias = Add restriction alias"),
                    ui.forms.FormSpec[Request[Any, RedstoneSquid]](
                        item.label,
                        (
                            ui.forms.TextField(
                                key="alias", label=tr(t"bot-tags-view-new-alias = New alias"), maximum=100
                            ),
                        ),
                    ),
                    key="restriction-alias",
                    on_submit=partial(self._add_selected_alias, revision),
                )
            )
        return tuple(nodes)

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
                *(
                    (
                        ui.action(
                            tr(t"bot-tags-view-drop-unofficial = Remove from builds"),
                            partial(self._drop_unofficial, item),
                            key="drop-unofficial",
                            tone=ui.Tone.DANGER,
                        ),
                    )
                    if TAG_PROPOSAL_REJECT in self.grants
                    else ()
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
        await self._refresh()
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

    async def _drop_unofficial(self, item: UnofficialName, event: PressEvent[RedstoneSquid]) -> None:
        if not await self.grants.confirm(event, TAG_PROPOSAL_REJECT):
            return
        result = await (await self.edits.application()).tag_review.drop(item.kind, item.name)
        await self._refresh()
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

    async def _choose_restriction(self, event: PressEvent[RedstoneSquid]) -> None:
        await pick(
            event,
            "approved_restrictions",
            tr(t"tags-choose-restriction = Choose restriction"),
            self._restriction_picked,
        )

    async def _restriction_picked(self, _event: ActionEvent, item: Suggestion) -> None:
        self._restriction = (item, await (await self.edits.application()).restrictions.alias_revision(item.value))
        self._build_tabs()

    @requires_grant(RESTRICTION_ALIAS_CREATE)
    async def _add_selected_alias[ContextT](self, revision: Revision, event: ui.SubmitEvent[ContextT]) -> None:
        try:
            await self.edits.bind_many(ALIAS_EDIT, (revision,)).save(
                AliasValues(alias=str(event.values["alias"])).edit_values(),
                tr(t"tags-history-alias = Add restriction alias"),
            )
        except AliasAlreadyAddedError:
            await event.notice(tr(t"tags-alias-already-exists = That alias is already on this restriction."))
            return
        await event.notice(tr(t"bot-tags-view-restriction-alias-added = Restriction alias added."))

    async def _propose[ContextT](self, event: ui.SubmitEvent[ContextT]) -> None:
        account_id = self._actor_account_id
        if account_id is None:
            await event.notice(tr(t"tags-account-consent-required = A linked, consented account is required."))
            return
        form = _ProposalForm.from_submission(event)
        name = form.name
        value_type = form.value_type
        query_name = form.query_name
        if not query_name:
            candidate = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:64]
            if candidate and candidate[0].isalpha():
                query_name = candidate
        tag_id = await (await self.edits.application()).tags.reserve_identity()
        await self.edits.bind(PROPOSAL_EDIT, tag_target(tag_id), 0).save(
            ProposalValues(
                display_name=name, value_type=value_type, edition=form.edition, query_name=query_name
            ).edit_values(),
            tr(t"tags-history-proposal = Propose showcase tag"),
        )
        await event.notice(
            md_tr(
                t"bot-tags-view-tag-is-awaiting-staff-approval = Tag #{tag_id!s} is awaiting staff approval.",
            )
        )

    async def _request_moderation(
        self,
        tag: TagDefinition,
        action: str,
    ) -> None:
        self._pending_action = (tag, action)
        self._decision = widgets.Decision[ComponentsV2Target, Request[Any, RedstoneSquid]](
            tr(t"tags-public-catalogue-warning = This changes the public tag catalogue and cannot be undone here."),
            (
                widgets.DecisionOption("confirm", tr(t"bot-tags-view-confirm = Confirm"), ui.Tone.DANGER),
                widgets.DecisionOption("cancel", tr(t"bot-tags-view-cancel = Cancel")),
            ),
            key="tag-moderation",
        ).build_component(on_decide=self._decide)

    async def _decide(
        self, event: widgets.TransitionEvent[widgets.DecisionState, Request[Any, RedstoneSquid]], choice: str
    ) -> None:
        pending = self._pending_action
        if pending is None or choice == "cancel":
            self._pending_action = None
            self._decision = None
            return
        tag, action = pending
        node = {
            "approve": TAG_PROPOSAL_APPROVE,
            "reject": TAG_PROPOSAL_REJECT,
            "archive": TAG_PROPOSAL_ARCHIVE,
        }[action]
        if not await self.grants.confirm(event.source, node):
            self._pending_action = None
            self._decision = None
            return
        status = {
            "approve": TagModerationStatus.APPROVED,
            "reject": TagModerationStatus.REJECTED,
            "archive": TagModerationStatus.ARCHIVED,
        }[action]
        if status is TagModerationStatus.APPROVED:
            # Final, so it skips the undo history; approving also tags the builds naming it.
            await (await self.edits.application()).tag_review.approve_proposal(tag.id, tag.revision)
            await self._refresh()
        else:
            await self.edits.bind(MODERATION_EDIT, tag_target(tag.id), tag.revision).save(
                ModerationValues(status=status).edit_values(),
                _action_label(action),
            )
        tag_name = tag.display_name
        self._pending_action = None
        self._decision = None
        await event.source.notice(
            md_tr(t"""
            bot-tags-view-moderated = {{ {action} ->
                [approve] Approved **{tag_name}**.
                [reject] Rejected **{tag_name}**.
               *[archive] Archived **{tag_name}**.
            }}
            """)
        )


_UNOFFICIAL_SOURCES: dict[UnofficialKind, str] = {
    "restriction": "approved_restrictions",
    "pattern": "approved_patterns",
    "showcase": "approved_showcase_tags",
}


def _unofficial_summary(item: UnofficialName) -> Text:
    kind, count = item.kind, item.builds
    return tr(
        t"""
        bot-tags-view-unofficial-summary = {{ {kind} ->
            [restriction] Restriction
            [pattern] Pattern
           *[showcase] Tag
        }} · {{ {count} ->
            [one] 1 build
           *[other] {count} builds
        }}
        """
    )


def _tag_summary(tag: TagDefinition) -> str:
    return f"{tag.display_name} · {tag.semantic_kind.value} · {tag.value_type.value}"


def _action_label(action: str) -> ui.TextLike:
    return {
        "approve": tr(t"bot-tags-view-approve = Approve"),
        "reject": tr(t"bot-tags-view-reject = Reject"),
        "archive": tr(t"bot-tags-view-archive = Archive"),
    }[action]


class _ProposalForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"bot-tags-view-propose-showcase-tag = Propose showcase tag")

    name = ui.forms.TextField(label=tr(t"bot-tags-view-display-name = Display name"), maximum=80)
    value_type = ui.forms.ChoiceField(
        label=tr(t"bot-tags-view-value-type = Value type"),
        default=TagValueType.NONE,
        options=tuple(ui.forms.ChoiceOption(kind.value, kind.value.title(), kind) for kind in TagValueType),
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
