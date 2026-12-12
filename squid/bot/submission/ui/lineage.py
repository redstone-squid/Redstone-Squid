"""Explore approved design relationships and confirm attribution."""

from functools import partial
from typing import Any, Self, override

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import truncate_display_text
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.models import Build
from squid.core.i18n import tr
from squid_i18n import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()
type Node = sl.LayoutNode[ComponentsV2Target, AppRequest]


class LineageScreen(sd.Screen[None, Any, RedstoneSquid]):
    """Move one generation at a time, keeping source credits with each design."""

    policy = sd.ResponseSpec(audience="personal", timeout=600, max_messages=2)
    confirmed: bool = sl.state(False)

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
        relatives = await app.build_queries.get_public_summaries(identifiers, include_record_counts=False)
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
            sl.heading(tr(t"lineage-title = Design lineage · #{identifier!s}")),
            sl.paragraph(build_label(self.build, formal=True)),
        ]
        if subtitle := build_subtitle(self.build):
            nodes.append(sl.note(subtitle))
        if not self.relatives:
            return *nodes, sl.note(tr(t"lineage-empty = No published relatives yet."))
        children: list[Node] = []
        for relative in self.relatives:
            source = self.build.predecessor_id == relative.id
            label = build_label(relative)
            creators = ", ".join(creator.name for creator in relative.creators)
            title = Text(t"#{relative.id!s} · {label}")
            if creators:
                title = Text(t"{title} · {creators}")
            row = sl.stack(
                sl.paragraph(truncate_display_text(title.resolve(), 550)),
                sl.action_row(
                    sl.action(
                        tr(t"lineage-open = Open build"), partial(self._open, relative.id), key=f"build-{relative.id}"
                    ),
                    sl.routed_action(
                        tr(t"lineage-explore = Explore lineage"),
                        self.open_detail.custom_id(build_id=relative.id),
                        key=f"lineage-{relative.id}",
                    ),
                ),
            ).unbreakable()
            if source:
                nodes.extend((sl.heading(tr(t"lineage-source = Based on")), row))
                if self.build.iteration_note:
                    nodes.append(sl.paragraph(sl.plain(self.build.iteration_note)))
                if self.confirmed:
                    nodes.append(sl.note(tr(t"lineage-confirmed = A creator of this variation confirmed the source.")))
                elif self.may_confirm:
                    nodes.append(
                        sl.action_row(
                            sl.action(tr(t"lineage-confirm = Confirm source as creator"), self._confirm, key="confirm")
                        )
                    )
                else:
                    nodes.append(
                        sl.note(tr(t"lineage-unconfirmed = Awaiting confirmation from a creator of this variation."))
                    )
            else:
                children.append(row)
        if children:
            nodes.append(
                sl.paginated(*children, key="variations", title=tr(t"lineage-variations = Variations"), page_size=3)
            )
        return tuple(nodes)

    async def _open(self, build_id: int, event: sl.ActionEvent[AppRequest]) -> None:
        routes = event.context.client.ui_router
        await routes.dispatch(event.context, routes.resolve(f"/builds/{build_id}"))

    async def _confirm(self, event: sl.ActionEvent[AppRequest]) -> None:
        request = event.context
        actor = await request.client.actors.resolve(request, refresh=True)
        editor = request.client.application_for(actor).submission_finalization.editor
        if editor is None:
            raise ScreenUnavailable(tr(t"lineage-offline = Source confirmation is unavailable."))
        await editor.confirm_lineage(self.build.id, self.build.revision)
        self.confirmed = True
