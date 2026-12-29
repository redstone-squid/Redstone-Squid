"""Explore approved design relationships and confirm attribution."""

from collections.abc import Awaitable, Iterator
from dataclasses import KW_ONLY
from functools import partial
from typing import Any, Self, override

import squid_ui as ui
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue import build
from squid.bot.catalogue.build_label import build_label, build_reference, build_subtitle
from squid.bot.catalogue.discovery import open_build
from squid.bot.routes import AppContent, AppNode, AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.form import start_split, start_variation
from squid.bot.ui import truncate_display_text
from squid.bot.utils.permissions import Grants
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.models import Build
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_CREATE, BUILD_SUBMISSION_EDIT
from squid_i18n import Text
from squid_ui.ext.discord import ResponseSpec, Screen

router = AppRoutes()


class BuildLineage(ui.Reactive):
    """Check for related designs only when a reader expands an approved build."""

    def __init__(self, projection: Awaitable[build.View | None], *, client: RedstoneSquid, grants: Grants) -> None:
        self.projection = projection
        self.client = client
        self.grants = grants
        ui.contribute(build.related, self.lineage)
        ui.contribute(build.manage, self.variation)

    @ui.resource(pending=ui.resources.PendingMode.ATOMIC)
    async def has_lineage(self) -> bool:
        view = await self.projection
        if view is None or not view.approved:
            return False
        if view.build.predecessor_id is not None:
            return True
        successors, _ = await self.client.current_application().build_queries.iterations(view.build)
        return bool(successors)

    def lineage(self, view: build.View) -> Iterator[ui.semantic.Action]:
        if view.approved and (lineage := self.has_lineage.latest_ready) is not None and lineage.value:
            yield ui.action(
                tr(t"build-lineage-action = Iterations"),
                LineageScreen.open.bind(build_id=view.id),
            )

    def variation(self, view: build.View) -> Iterator[ui.semantic.Action]:
        if view.approved and BUILD_SUBMISSION_CREATE in self.grants:
            yield ui.action(
                tr(t"build-variation-action = Submit a variation"),
                start_variation.bind(build_id=view.id),
            )
            if BUILD_SUBMISSION_EDIT in self.grants:
                yield ui.action(tr(t"build-split-action = Split into new draft"), start_split.bind(build_id=view.id))


class LineageScreen(Screen[None, Any, RedstoneSquid]):
    """Move one generation at a time, keeping source credits with each design."""

    build: Build
    relatives: tuple[PublicBuildSummary, ...]
    _: KW_ONLY
    initially_confirmed: bool
    may_confirm: bool

    policy = ResponseSpec(audience="personal", timeout=600, max_messages=2)
    confirmed: bool = ui.state(False)

    @override
    def setup(self) -> None:
        self.confirmed = self.initially_confirmed

    @router.route("/builds/{build_id}/lineage")
    @classmethod
    async def open(cls, request: AppRequest, build_id: int) -> Self:
        actor = await request.client.actors.resolve(request, refresh=True)
        app = request.client.application_for(actor)
        build = await app.build_queries.get_public(build_id)
        successors, _ = await app.build_queries.iterations(build)
        identifiers = [identifier for identifier in (build.predecessor_id, *successors) if identifier is not None]
        relatives = await app.build_queries.get_public_summaries(identifiers, include_holding=False)
        editor = app.submission_finalization.editor
        return cls(
            build,
            tuple(relatives),
            initially_confirmed=editor is not None and await editor.lineage_confirmed(build_id, build.revision),
            may_confirm=editor is not None and actor.linked_account_id in build.credited_creator_account_ids,
        )

    @override
    def render(self) -> AppContent:
        identifier = self.build.id
        subtitle = build_subtitle(self.build)
        source = next((relative for relative in self.relatives if relative.id == self.build.predecessor_id), None)
        variations = [relative for relative in self.relatives if relative is not source]
        return (
            ui.heading(tr(t"lineage-title = Design lineage · #{identifier!s}")),
            ui.paragraph(build_label(self.build, formal=True)),
            subtitle is not None and ui.note(subtitle),
            not self.relatives and ui.note(tr(t"lineage-empty = No published relatives yet.")),
            *(self._source(source) if source is not None else ()),
            bool(variations)
            and ui.paginated(*map(self._relative, variations), title=tr(t"lineage-variations = Variations")),
        )

    def _source(self, source: PublicBuildSummary) -> AppContent:
        """The build this one is based on, and whether one of its creators confirmed that."""
        return (
            ui.heading(tr(t"lineage-source = Based on")),
            self._relative(source),
            self.build.iteration_note and ui.paragraph(ui.plain(self.build.iteration_note)),
            self.confirmed and ui.note(tr(t"lineage-confirmed = A creator of this variation confirmed the source.")),
            not self.confirmed
            and self.may_confirm
            and ui.action_row(ui.action(tr(t"lineage-confirm = Confirm source as creator"), self._confirm)),
            not self.confirmed
            and not self.may_confirm
            and ui.note(tr(t"lineage-unconfirmed = Awaiting confirmation from a creator of this variation.")),
        )

    def _relative(self, relative: PublicBuildSummary) -> AppNode:
        label = build_reference(relative)
        creators = ", ".join(creator.name for creator in relative.creators)
        title = Text(t"#{relative.id!s} · {label}")
        if creators:
            title = Text(t"{title} · {creators}")
        return ui.stack(
            ui.paragraph(truncate_display_text(title.resolve(), 550)),
            ui.action_row(
                ui.action(
                    tr(t"lineage-open = Open build"),
                    partial(open_build, relative.id),
                    key=f"build-{relative.id}",
                    mode=ui.NAVIGATION_MODE,
                ),
                ui.action(
                    tr(t"lineage-explore = Explore lineage"),
                    self.open.bind(build_id=relative.id),
                    in_place=True,
                ),
            ),
            key=f"relative-{relative.id}",
        ).unbreakable()

    async def _confirm(self, event: ui.ActionEvent[AppRequest]) -> None:
        request = event.context
        actor = await request.client.actors.resolve(request, refresh=True)
        editor = request.client.application_for(actor).submission_finalization.editor
        if editor is None:
            raise ScreenUnavailable(tr(t"lineage-offline = Source confirmation is unavailable."))
        await editor.confirm_lineage(self.build.id, self.build.revision)
        self.confirmed = True
