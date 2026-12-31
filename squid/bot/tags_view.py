"""The tag library: browse tags by kind and group, and propose tags. Staff review names in `/review`.

Tags are put on a build from the build's own editor, not here.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import KW_ONLY, dataclass
from functools import partial
from typing import Any, Literal, Self, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.edit_controller import EditController
from squid.bot.frame import Confirmation, ScreenFrame
from squid.bot.moderation import ReviewInbox
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.tag_review import VALUE_TYPES
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants, requires_grant
from squid.core.actors import Actor
from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.errors import AliasAlreadyAddedError
from squid.core.edits.domain import EditTarget
from squid.core.permissions.domain.catalogue import (
    RESTRICTION_ALIAS_CREATE,
    TAG_PROPOSAL_APPROVE,
    TAG_PROPOSAL_ARCHIVE,
    TAG_PROPOSAL_LIST,
)
from squid.core.search.application.parser import tag_filter
from squid.core.tags.application.edits import (
    ALIAS_EDIT,
    MODERATION_EDIT,
    PROPOSAL_EDIT,
    AliasValues,
    ModerationValues,
    ProposalValues,
)
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.core.versions.domain import Edition
from squid.core.vocabulary import PATTERN_GROUPS, RESTRICTION_TYPES
from squid_i18n import Text, inline_code, md_tr
from squid_ui.ext.discord import ActionEvent, PressEvent, Request, ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()

type _Context = Request[Any, RedstoneSquid]
type _Node = ui.LayoutNode[ComponentsV2Target, _Context]
type _Browser[ItemT] = widgets.Browser[ItemT, ComponentsV2Target, _Context]
type _Tab = widgets.Tab[ComponentsV2Target, _Context]


@dataclass(frozen=True, slots=True)
class TagLibrary:
    """Everything the screen lists."""

    published: Mapping[TagSemanticKind, Mapping[str, tuple[TagDefinition, ...]]]
    """Tags in rules order, by kind and then by the group they are listed under."""


class TagsScreen(Screen[None, Any, RedstoneSquid]):
    """The tag library.

    Published tags sit under a tab per kind and a subtab per group, so each list usually
    fits one page.
    """

    client: RedstoneSquid
    actor: Callable[[], Awaitable[Actor]]
    _: KW_ONLY
    actor_account_id: int | None
    grants: Grants

    policy = ResponseSpec(nav=ui.nav.jump, timeout=300, session=SessionSpec("tags"))
    _actor_account_id: int | None = ui.state(None)

    @override
    def setup(self) -> None:
        self.edits = EditController(self.client, self.actor, self.library.reload)
        self._actor_account_id = self.actor_account_id
        self.confirmation = Confirmation(self.grants)
        self.navigation = widgets.Navigation()
        self._published = {
            (kind, group): self._tag_list(kind, group) for kind, groups in _GROUPS.items() for group in groups
        }
        self._groups = {kind: widgets.Tabs(partial(self._group_tabs, kind), key=f"{kind}-tabs") for kind in _KINDS}
        self._tabs = widgets.Tabs(self._kind_tabs, key="tags-tabs")

    @router.route("/tags")
    @classmethod
    async def open(cls, request: AppRequest) -> Self:
        """Open the library, with the staff actions the opener's grants allow."""
        actor = await request.client.actors.resolve(request)
        return cls(
            request.client,
            partial(request.client.actors.resolve, request, refresh=True),
            actor_account_id=actor.account_id,
            grants=await Grants.load(
                request,
                TAG_PROPOSAL_LIST,
                TAG_PROPOSAL_APPROVE,
                TAG_PROPOSAL_ARCHIVE,
                RESTRICTION_ALIAS_CREATE,
            ),
        )

    @ui.resource
    async def library(self) -> TagLibrary:
        published = await (await self.edits.application()).tags.public_definitions()
        groups: dict[TagSemanticKind, dict[str, list[TagDefinition]]] = {kind: {} for kind in _KINDS}
        for tag in sorted(published, key=lambda tag: tag.rules_order):
            groups[tag.semantic_kind].setdefault(_group_key(tag), []).append(tag)
        return TagLibrary(
            {kind: {group: tuple(tags) for group, tags in listed.items()} for kind, listed in groups.items()},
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

    def _kind_tabs(self) -> Sequence[_Tab]:
        return tuple(widgets.Tab(str(kind), label, partial(self._kind_content, kind)) for kind, label in _KINDS.items())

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
            actions=(
                self._propose_control(),
                TAG_PROPOSAL_LIST in self.grants
                and ui.action(tr(t"tags-review-names = Review tag names"), ReviewInbox.open.bind(tab="tags")),
            ),
        )

    def _propose_control(self) -> ui.semantic.FormTrigger[_Context]:
        label = tr(t"bot-tags-view-propose-tag = Request measurement")
        return ui.form_trigger(label, _ProposalForm().spec(), on_submit=self._propose)

    def _tag_detail(self, tag: TagDefinition) -> tuple[_Node, ...]:
        aliases = ", ".join(tag.alias_names)
        broader = ", ".join(broader.display_name for broader in tag.broader_tags)
        value = VALUE_TYPES.get(tag.value_type)
        can_alias = tag.semantic_kind is TagSemanticKind.RESTRICTION and RESTRICTION_ALIAS_CREATE in self.grants
        can_archive = tag.authority is TagAuthority.USER and TAG_PROPOSAL_ARCHIVE in self.grants
        return (
            ui.section(
                tag.description and ui.paragraph(tag.description),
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
                ),
                title=ui.heading(tag.display_name, level=3),
            ),
            ui.actions(
                ui.action(
                    tr(t"bot-tags-view-show-builds = Show builds"),
                    BuildBrowseScreen.open_tag_builds.bind(tag_id=tag.id),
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
                    on_submit=partial(self._revise, tag),
                ),
                can_archive
                and ui.action(
                    tr(t"bot-tags-view-archive = Archive"),
                    partial(self._request_archive, tag),
                    tone=ui.Tone.DANGER,
                ),
                overflow="menu",
            ),
        )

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

    async def _request_archive(self, tag: TagDefinition, _event: PressEvent[RedstoneSquid]) -> None:
        tag_name = tag.display_name
        self.confirmation.ask(
            tr(t"tags-archive-title = Archive tag"),
            md_tr(t"tags-archive-confirm = Archive **{tag_name}**?"),
            confirm=tr(t"bot-tags-view-archive = Archive"),
            on_confirm=partial(self._archive, tag),
            note=tr(
                t"tags-public-catalogue-warning = This changes the public tag catalogue and cannot be undone here."
            ),
            requires=(TAG_PROPOSAL_ARCHIVE,),
            key="tag-moderation",
        )

    async def _archive(self, tag: TagDefinition, _event: ActionEvent[RedstoneSquid]) -> None:
        await self.edits.bind(MODERATION_EDIT, EditTarget.tag(tag.id), tag.revision).save(
            ModerationValues(status=TagModerationStatus.ARCHIVED).edit_values(),
            tr(t"bot-tags-view-archive = Archive"),
        )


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


class _ProposalForm(ui.forms.Form[Request[Any, Any]]):
    title = tr(t"bot-tags-view-propose-showcase-tag = Request measurement")

    name = ui.forms.TextField(label=tr(t"bot-tags-view-display-name = Display name"), maximum=80)
    value_type = ui.forms.ChoiceField(
        label=tr(t"bot-tags-view-value-type = Value type"),
        default=TagValueType.NUMERIC,
        options=tuple(ui.forms.ChoiceOption(kind.value, label, kind) for kind, label in VALUE_TYPES.items()),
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
