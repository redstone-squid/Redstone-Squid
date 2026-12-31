"""Staff decide tag names that match no official tag, and the tags members propose."""

from collections.abc import Awaitable, Callable
from dataclasses import KW_ONLY
from functools import partial
from typing import TYPE_CHECKING, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.edit_controller import EditController
from squid.bot.frame import Confirmation
from squid.bot.lookup import pick
from squid.bot.page_source import PageSource
from squid.bot.routes import AppContent, AppRequest
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants
from squid.core.actors import Actor
from squid.core.builds.application.tag_review import MappingResult, OneOffName, ReviewedName
from squid.core.builds.domain.tags import UnresolvedTagKind
from squid.core.edits.domain import EditTarget, Revision
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.domain.catalogue import TAG_PROPOSAL_APPROVE, TAG_PROPOSAL_REJECT
from squid.core.suggestions.domain import Suggestion
from squid.core.tags.application.edits import MODERATION_EDIT, ModerationValues
from squid.core.tags.application.services import TagProposal
from squid.core.tags.domain import TagModerationStatus, TagValueType
from squid_i18n import NUMBER, Text, md_tr, timestamp_text
from squid_ui.content.text import md
from squid_ui.ext.discord import ActionEvent, PressEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

type _Name = ReviewedName | OneOffName

VALUE_TYPES = {
    TagValueType.NUMERIC: tr(t"bot-tags-view-value-numeric = A number"),
    TagValueType.TEXT: tr(t"bot-tags-view-value-text = Text"),
    TagValueType.BOOLEAN: tr(t"bot-tags-view-value-boolean = Yes or no"),
}
_SOURCES: dict[UnresolvedTagKind, str] = {
    "restriction": "approved_restrictions",
    "pattern": "approved_patterns",
    "showcase": "approved_showcase_tags",
}


class TagNameReview(ui.Component[ComponentsV2Target, AppRequest]):
    """Browse the names waiting on staff and decide one at a time.

    With `one_off`, lists the names only one build has, each with the words of its post around it.
    Otherwise lists the names several builds share, and members' proposals.
    """

    client: RedstoneSquid
    _: KW_ONLY
    actor: Callable[[], Awaitable[Actor]]
    grants: Grants
    confirmation: Confirmation
    one_off: bool = False

    @override
    def setup(self) -> None:
        self._tag_names: dict[str, str] = {}
        self.browser = widgets.Browser[_Name, ComponentsV2Target, AppRequest](
            PageSource[_Name](self._listing),
            key="one-off-names" if self.one_off else "tag-names",
            identity=lambda item: f"{item.kind}:{item.name}",
            label=lambda item: item.name,
            summary=_summary,
            detail=self._detail,
            pagination=ui.pages.auto(size=10),
            empty=ui.paragraph(tr(t"tag-review-empty = No tag names are waiting.")),
        )
        self.edits = EditController(self.client, self.actor, self._refresh)

    async def _refresh(self) -> None:
        self.browser.session.refresh()

    async def _listing(self, selector: PageSelector, page_size: int) -> Page[_Name]:
        application = await self.edits.application()
        if not self.one_off:
            page = await application.tag_review.page(selector, page_size)
            return page.with_items(page.items)
        if not self._tag_names:
            tags = await application.tags.public_definitions()
            self._tag_names = {tag.stable_key: tag.display_name for tag in tags}
        names = await application.tag_review.one_offs(selector, page_size, suggested=None)
        return names.with_items(names.items)

    @override
    def render(self) -> AppContent:
        return (self.browser,)

    def _detail(self, item: _Name) -> AppContent:
        proposal = item.proposal if isinstance(item, ReviewedName) else None
        if proposal is not None and proposal.definition.value_type != TagValueType.NONE:
            return self._measurement(proposal)
        approves, rejects = TAG_PROPOSAL_APPROVE in self.grants, TAG_PROPOSAL_REJECT in self.grants
        builds = (item.build_id,) if isinstance(item, OneOffName) else item.examples
        suggestions = item.suggestions[:2] if isinstance(item, OneOffName) else ()
        return (
            ui.section(
                ui.paragraph(_about(item)),
                ui.note(
                    tr(
                        t"tag-review-help = Changing the name to a tag gives its builds that tag instead. Each build gets an edit in its history."
                    )
                ),
                title=ui.heading(item.name, level=3),
            ),
            bool(builds)
            and ui.action_row(
                *(
                    ui.action(
                        tr(t"tag-review-open-build = Open #{build_id}"),
                        BuildBrowseScreen.open_detail.bind(build_id=build_id),
                    )
                    for build_id in builds[:3]
                )
            ),
            ui.actions(
                *(
                    ui.action(
                        tr(t"tag-review-suggestion = Change to {tag}"), partial(self._use_suggestion, item, key, tag)
                    )
                    for key in suggestions
                    if approves and (tag := self._tag_names.get(key)) is not None
                ),
                approves and ui.action(tr(t"tag-review-choose = Change to another tag…"), partial(self._choose, item)),
                approves
                and item.kind == "showcase"
                and ui.action(
                    tr(t"tag-review-approve = Approve as a new tag"),
                    partial(self._ask_approve, item, proposal),
                    tone=ui.Tone.SUCCESS,
                ),
                rejects
                and ui.action(
                    tr(t"tag-review-remove = Remove from builds") if builds else tr(t"tag-review-reject = Reject"),
                    partial(self._ask_drop, item),
                    tone=ui.Tone.DANGER,
                ),
                overflow="wrap",
            ),
        )

    def _measurement(self, proposal: TagProposal) -> AppContent:
        tag = proposal.definition
        value = VALUE_TYPES.get(tag.value_type)
        return (
            ui.section(
                ui.paragraph(_proposed_by(proposal)),
                ui.fields(
                    value is not None and ui.field(tr(t"bot-tags-view-value = Value"), value),
                    tag.edition is not None and ui.field(tr(t"bot-version-tracking-edition = Edition"), tag.edition),
                    ui.field(tr(t"bot-tags-view-query-field = Query field"), tag.query_name or "—"),
                ),
                title=ui.heading(tag.display_name, level=3),
            ),
            ui.actions(
                TAG_PROPOSAL_APPROVE in self.grants
                and ui.action(
                    tr(t"tag-review-approve = Approve as a new tag"),
                    partial(self._ask_approve, ReviewedName("showcase", tag.display_name, 0, (), proposal), proposal),
                    tone=ui.Tone.SUCCESS,
                ),
                TAG_PROPOSAL_REJECT in self.grants
                and ui.action(tr(t"tag-review-reject = Reject"), partial(self._reject, proposal), tone=ui.Tone.DANGER),
                overflow="wrap",
            ),
        )

    async def _choose(self, item: _Name, event: PressEvent[RedstoneSquid]) -> None:
        async def chosen(event: ui.ActionEventView, tag: Suggestion) -> None:
            await self._map(item, tag.value, tag.label, event)

        await pick(
            event,
            _SOURCES[item.kind],
            tr(t"tag-review-pick = Choose the official tag"),
            chosen,
            confirm=tr(t"tag-review-pick-confirm = Change to this tag"),
        )

    async def _use_suggestion(self, item: _Name, key: str, tag: str, event: PressEvent[RedstoneSquid]) -> None:
        await self._map(item, key, tag, event)

    async def _map(self, item: _Name, key: str, tag: ui.TextLike, event: ui.ActionEventView) -> None:
        if not await self.grants.confirm(event, TAG_PROPOSAL_APPROVE):
            return
        result = await (await self.edits.application()).tag_review.map(item.kind, item.name, key)
        name = item.name
        await self._decided(event, md_tr(t"tag-review-mapped = Changed **{name}** to **{tag}**."), result)

    async def _ask_approve(self, item: _Name, proposal: TagProposal | None, _event: PressEvent[RedstoneSquid]) -> None:
        name = item.name
        self.confirmation.ask(
            tr(t"tag-review-approve = Approve as a new tag"),
            md_tr(t"tag-review-confirm-approve = Add **{name}** to the public tags?"),
            confirm=tr(t"tag-review-approve = Approve as a new tag"),
            on_confirm=partial(self._approve, item, proposal),
            note=tr(t"tag-review-final = This cannot be undone here."),
            requires=(TAG_PROPOSAL_APPROVE,),
            tone=ui.Tone.SUCCESS,
            key="approve-tag-name",
        )

    async def _approve(self, item: _Name, proposal: TagProposal | None, event: ActionEvent[RedstoneSquid]) -> None:
        seen = (
            None if proposal is None else Revision(EditTarget.tag(proposal.definition.id), proposal.definition.revision)
        )
        result = await (await self.edits.application()).tag_review.approve(item.name, seen)
        name = item.name
        await self._decided(event, md_tr(t"tag-review-approved = Approved **{name}**."), result)

    async def _ask_drop(self, item: _Name, _event: PressEvent[RedstoneSquid]) -> None:
        name, count = item.name, _builds(item)
        self.confirmation.ask(
            tr(t"tag-review-remove-title = Remove tag name"),
            md_tr(
                t"""
                tag-review-confirm-remove = {{ {NUMBER(count)} ->
                    [0] Reject the proposed tag **{name}**?
                    [one] Remove **{name}** from {NUMBER(count)} build?
                   *[other] Remove **{name}** from {NUMBER(count)} builds?
                }}
                """
            ),
            confirm=tr(t"tag-review-remove-confirm = Remove"),
            on_confirm=partial(self._drop, item),
            note=tr(t"tag-review-final = This cannot be undone here."),
            requires=(TAG_PROPOSAL_REJECT,),
            key="remove-tag-name",
        )

    async def _drop(self, item: _Name, event: ActionEvent[RedstoneSquid]) -> None:
        result = await (await self.edits.application()).tag_review.drop(item.kind, item.name)
        name = item.name
        await self._decided(event, md_tr(t"tag-review-removed = Removed **{name}**."), result)

    async def _reject(self, proposal: TagProposal, event: PressEvent[RedstoneSquid]) -> None:
        if not await self.grants.confirm(event, TAG_PROPOSAL_REJECT):
            return
        tag = proposal.definition
        await self.edits.bind(MODERATION_EDIT, EditTarget.tag(tag.id), tag.revision).save(
            ModerationValues(status=TagModerationStatus.REJECTED).edit_values(), tr(t"tag-review-reject = Reject")
        )

    async def _decided(self, event: ui.ActionEventView, outcome: Text, result: MappingResult) -> None:
        """Move on, and say which builds kept the name. The name leaving the list confirms the rest."""
        await self._refresh()
        if result.failed:
            builds = ", ".join(f"#{build_id}" for build_id in result.failed[:10])
            await event.notice(
                md_tr(
                    t"tag-review-failed = {outcome} These builds could not change, such as for an edition conflict: {builds}"
                )
            )


def _builds(item: _Name) -> int:
    return 1 if isinstance(item, OneOffName) else item.builds


def _summary(item: _Name) -> Text:
    name, about = item.name, _about(item)
    return md(t"**{name}** · {about}")


def _about(item: _Name) -> Text:
    """The kind of name, how many builds have it, and the words around it or who proposed it."""
    kind, count = item.kind, _builds(item)
    text = tr(
        t"""
        tag-review-about = {{ {kind} ->
            [restriction] Restriction
            [pattern] Pattern
           *[showcase] Community tag
        }} · {{ {count} ->
            [0] no builds
            [one] 1 build
           *[other] {count} builds
        }}
        """
    )
    if isinstance(item, OneOffName):
        if (found := item.excerpt) is None:
            return text
        before, name, after = found.before, found.name, found.after
        return md(t"{text}\n…{before}**{name}**{after}…")
    return text if item.proposal is None else Text(t"{text}\n{_proposed_by(item.proposal)}")


def _proposed_by(proposal: TagProposal) -> Text:
    proposer = proposal.proposer.name if proposal.proposer is not None else None
    when = timestamp_text(proposal.definition.created_at.to_stdlib(), style="R")
    if proposer is None:
        return tr(t"bot-tags-view-proposed = Proposed {when}")
    return tr(t"bot-tags-view-proposed-by = Proposed by {proposer} {when}")
