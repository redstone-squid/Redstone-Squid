"""Small lists of approved builds that open in the full catalogue."""

from collections.abc import Sequence
from functools import partial
from typing import TYPE_CHECKING, Any, override

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.ui import tr, truncate_display_text
from squid.core.builds.application.queries import PublicBuildSummary
from squid_i18n import Text

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

router = AppRoutes()


async def open_build(build_id: int, event: sd.PressEvent[RedstoneSquid]) -> None:
    routes = event.context.client.ui_router
    await routes.dispatch(event.context, routes.resolve(f"/builds/{build_id}"))


def build_entry(build: PublicBuildSummary) -> sd.ScreenNode[RedstoneSquid]:
    build_id = build.id
    label = truncate_display_text(build_label(build).resolve(), 180)
    lines = [Text(label)]
    if subtitle := build_subtitle(build):
        lines.append(Text(truncate_display_text(subtitle.resolve(), 180)))
    if build.creators:
        lines.append(Text(truncate_display_text(", ".join(c.name for c in build.creators), 160)))
    return sl.cluster(
        sl.paragraph(Text.join("\n", lines)),
        sl.action_row(
            sl.action(
                tr(t"record-browse-open-holder = Open build #{build_id!s}"),
                partial(open_build, build.id),
                key=f"build-{build.id}",
            )
        ),
    ).unbreakable()


class SimilarScreen(sd.Screen[None, Any, Any]):
    policy = sd.ResponseSpec(audience="personal")

    def __init__(self, build_id: int, builds: Sequence[PublicBuildSummary]):
        self.build_id = build_id
        self.builds = builds

    @override
    def render(self) -> tuple[sd.ScreenNode[RedstoneSquid], ...]:
        build_id = self.build_id
        if not self.builds:
            return (sl.paragraph(tr(t"similar-empty = No similar builds yet.")),)
        return (
            sl.heading(tr(t"similar-title = Similar to #{build_id!s}")),
            *(build_entry(b) for b in self.builds),
        )


@router.route("/builds/{build_id}/similar")
async def similar_builds(request: AppRequest, build_id: int) -> SimilarScreen:
    return SimilarScreen(build_id, await request.client.current_application().build_queries.similar(build_id))
