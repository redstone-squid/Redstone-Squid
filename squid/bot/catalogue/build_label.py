"""Build names as shown to Discord readers."""

from collections.abc import Callable

from squid.core.builds.application.queries import CatalogueBuildRow, PublicBuildSummary
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Build
from squid.core.catalogue.domain import CatalogueName
from squid.core.i18n import tr
from squid.core.records.application.metrics import RecordHolderSummary
from squid.core.search.application.results import BuildSearchHit
from squid.core.submissions.application.reviews import PortfolioBuild
from squid.core.vocabulary import BUILD_STATUSES
from squid_i18n import Text

type LabelledBuild = (
    Build | CatalogueBuildRow | PublicBuildSummary | BuildSearchHit | RecordHolderSummary | PortfolioBuild
)

BUILD_CATEGORY_EMOJI = {
    BuildKind.DOOR: "🚪",
    BuildKind.EXTENDER: "↕️",
    BuildKind.UTILITY: "🔧",
    BuildKind.ENTRANCE: "🗝️",
    BuildKind.FLYING_MACHINE: "🛩️",
    BuildKind.OTHER: "📦",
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
    """The line under a build's label: what its catalogue name adds.

    A creator's name is followed by the catalogue name, and a catalogue name by any opening too
    complex for it. Record rows leave this out because the record names the category.
    """
    name = build.catalogue_name
    opening = name.opening.summary() if name.opening else None
    if not _given_name(build, name):
        return opening
    title = render_name(name.inline)
    return Text(t"{title}, {opening}") if opening else title


def build_reference(build: LabelledBuild, *, formal: bool = False) -> Text:
    """`build_label` with any complex opening after a comma, where no subtitle can follow."""
    label = build_label(build, formal=formal)
    name = build.catalogue_name
    if name.opening is None or _given_name(build, name):
        return label
    opening = name.opening.summary()
    return Text(t"{label}, {opening}")


def _given_name(build: LabelledBuild, name: CatalogueName) -> str | None:
    # A Build carries the raw name; the summaries carry it already checked against their title.
    if isinstance(build, Build):
        return name.distinct(build.display_name)
    return build.given_name
