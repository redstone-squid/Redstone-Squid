"""Build names as shown to Discord readers."""

from collections.abc import Callable

from squid.core.builds.application.queries import CatalogueBuildRow, PublicBuildSummary
from squid.core.builds.domain import BuildCategory, BuildStatus
from squid.core.builds.models import Build
from squid.core.catalogue.domain import CatalogueName
from squid.core.i18n import tr
from squid.core.notifications.domain import NotifiedBuild
from squid.core.records.application.metrics import RecordHolderSummary
from squid.core.search.application.results import BuildSearchHit
from squid.core.submissions.application.reviews import PortfolioBuild
from squid.core.vocabulary import BUILD_STATUSES
from squid_i18n import Text

type LabelledBuild = (
    Build
    | CatalogueBuildRow
    | PublicBuildSummary
    | BuildSearchHit
    | RecordHolderSummary
    | NotifiedBuild
    | PortfolioBuild
)

BUILD_CATEGORY_EMOJI = {
    BuildCategory.DOOR: "🚪",
    BuildCategory.EXTENDER: "↕️",
    BuildCategory.UTILITY: "🔧",
    BuildCategory.ENTRANCE: "🗝️",
    BuildCategory.OTHER: "📦",
}


def build_count(count: int | str) -> Text:
    """Use a number for exact counts and a label such as 100+ for a lower bound."""
    return tr(
        t"""
        creator-page-build-count = {{ $count ->
            [one] {count} build
           *[other] {count} builds
        }}
        """
    )


def build_label(
    build: LabelledBuild,
    *,
    formal: bool = False,
    render_name: Callable[[str], Text] = Text,
) -> Text:
    """Render the given or catalogue name, then add the review status and AI marker."""
    name = build.catalogue_name
    if name is None:
        assert isinstance(build, NotifiedBuild)
        return Text(f"#{build.id}")
    given = _given_name(build, name)
    title = render_name(given or (name.formal.first_line if formal else name.inline))
    status = build.submission_status if isinstance(build, Build) else build.status
    if status in (BuildStatus.PENDING, "pending"):
        title = Text(t"{BUILD_STATUSES[BuildStatus.PENDING]}: {title}")
    elif status in (BuildStatus.REJECTED, "rejected"):
        title = Text(t"{BUILD_STATUSES[BuildStatus.REJECTED]}: {title}")
    needs_verification = (
        build.details_need_verification
        if isinstance(build, RecordHolderSummary | PublicBuildSummary | PortfolioBuild)
        else build.ai_generated
    )
    return title + " 🤖" if needs_verification else title


def build_subtitle(build: LabelledBuild, *, render_name: Callable[[str], Text] = Text) -> Text | None:
    """The inline catalogue name for the line under a creator's name, or None when that name is absent.

    Screens about a build show it; record rows leave it out because the record names the category.
    """
    name = build.catalogue_name
    return render_name(name.inline) if name is not None and _given_name(build, name) else None


def _given_name(build: LabelledBuild, name: CatalogueName) -> str | None:
    # A Build carries the raw name; the summaries carry it already checked against their title.
    if isinstance(build, Build):
        return name.distinct(build.display_name)
    return build.given_name
