"""Explore approved design relationships and confirm attribution."""

from collections.abc import Awaitable, Iterator
from functools import partial
from typing import Any, Self, override

import squid_ui as ui
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue import build
from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.submission.form import start_variation
from squid.bot.ui import truncate_display_text
from squid.bot.utils.permissions import Grants
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.models import Build
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_CREATE
from squid_i18n import Text
from squid_ui.ext.discord import ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()
type Node = ui.LayoutNode[ComponentsV2Target, AppRequest]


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

    def lineage(self, view: build.View) -> Iterator[ui.semantic.RoutedAction]:
        if view.approved and (lineage := self.has_lineage.latest_ready) is not None and lineage.value:
            yield ui.routed_action(
                tr(t"build-lineage-action = Iterations"),
                LineageScreen.open_detail.custom_id(build_id=view.id),
                key="lineage",
            )

    def variation(self, view: build.View) -> Iterator[ui.semantic.RoutedAction]:
        if view.approved and BUILD_SUBMISSION_CREATE in self.grants:
            yield ui.routed_action(
                tr(t"build-variation-action = Submit a variation"),
                start_variation.custom_id(build_id=view.id),
                key="variation",
            )


class LineageScreen(Screen[None, Any, RedstoneSquid]):
    """Move one generation at a time, keeping source credits with each design."""

    policy = ResponseSpec(audience="personal", timeout=600, max_messages=2)
    confirmed: bool = ui.state(False)

    def __init__(
        self, build: Build, relatives: tuple[PublicBuildSummary, ...], *, confirmed: bool, may_confirm: bool
    ) -> None:
        self.build = build
        self.relatives = relatives
        self.confirmed = confirmed
        self.may_confirm = may_confirm

    @router.route("/builds/{build_id}/lineage")
    @classmethod
    async def open_detail(cls, request: AppRequest, build_id: int) -> Self:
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
            confirmed=editor is not None and await editor.lineage_confirmed(build_id, build.revision),
            may_confirm=editor is not None and actor.linked_account_id in build.credited_creator_account_ids,
        )

    @override
    def render(self) -> tuple[Node, ...]:
        identifier = self.build.id
        nodes: list[Node] = [
            ui.heading(tr(t"lineage-title = Design lineage · #{identifier!s}")),
            ui.paragraph(build_label(self.build, formal=True)),
        ]
        if subtitle := build_subtitle(self.build):
            nodes.append(ui.note(subtitle))
        if not self.relatives:
            return *nodes, ui.note(tr(t"lineage-empty = No published relatives yet."))
        children: list[Node] = []
        for relative in self.relatives:
            source = self.build.predecessor_id == relative.id
            label = build_label(relative)
            creators = ", ".join(creator.name for creator in relative.creators)
            title = Text(t"#{relative.id!s} · {label}")
            if creators:
                title = Text(t"{title} · {creators}")
            row = ui.stack(
                ui.paragraph(truncate_display_text(title.resolve(), 550)),
                ui.action_row(
                    ui.action(
                        tr(t"lineage-open = Open build"),
                        partial(self._open, relative.id),
                        key=f"build-{relative.id}",
                        mode=ui.NAVIGATION_MODE,
                    ),
                    ui.routed_action(
                        tr(t"lineage-explore = Explore lineage"),
                        self.open_detail.custom_id(build_id=relative.id),
                        key=f"lineage-{relative.id}",
                    ),
                ),
            ).unbreakable()
            if source:
                nodes.extend((ui.heading(tr(t"lineage-source = Based on")), row))
                if self.build.iteration_note:
                    nodes.append(ui.paragraph(ui.plain(self.build.iteration_note)))
                if self.confirmed:
                    nodes.append(ui.note(tr(t"lineage-confirmed = A creator of this variation confirmed the source.")))
                elif self.may_confirm:
                    nodes.append(
                        ui.action_row(
                            ui.action(tr(t"lineage-confirm = Confirm source as creator"), self._confirm, key="confirm")
                        )
                    )
                else:
                    nodes.append(
                        ui.note(tr(t"lineage-unconfirmed = Awaiting confirmation from a creator of this variation."))
                    )
            else:
                children.append(row)
        if children:
            nodes.append(
                ui.paginated(*children, key="variations", title=tr(t"lineage-variations = Variations"), page_size=3)
            )
        return tuple(nodes)

    async def _open(self, build_id: int, event: ui.ActionEvent[AppRequest]) -> None:
        await event.context.client.ui_router.dispatch(event.context, f"/builds/{build_id}")

    async def _confirm(self, event: ui.ActionEvent[AppRequest]) -> None:
        request = event.context
        actor = await request.client.actors.resolve(request, refresh=True)
        editor = request.client.application_for(actor).submission_finalization.editor
        if editor is None:
            raise ScreenUnavailable(tr(t"lineage-offline = Source confirmation is unavailable."))
        await editor.confirm_lineage(self.build.id, self.build.revision)
        self.confirmed = True
