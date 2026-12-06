"""Build names as shown to Discord readers."""

from collections.abc import Callable

from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build
from squid.core.notifications.domain import NotifiedBuild
from squid.core.records.application.metrics import RecordHolderSummary
from squid.core.search.application.results import BuildSearchHit
from squid.core.vocabulary import BUILD_STATUSES
from squid_i18n import Text


def build_label(
    build: Build | PublicBuildSummary | BuildSearchHit | RecordHolderSummary | NotifiedBuild,
    *,
    formal: bool = False,
    render_name: Callable[[str], Text] = Text,
) -> Text:
    """Decorate the first formal line or the inline name, after any search highlighting."""
    name = build.catalogue_name
    if name is None:
        assert isinstance(build, NotifiedBuild)
        return Text(f"#{build.id}")
    title = render_name(name.formal.first_line if formal else name.inline)
    status = build.submission_status if isinstance(build, Build) else build.status
    if status in (BuildStatus.PENDING, "pending"):
        title = Text(t"{BUILD_STATUSES[BuildStatus.PENDING]}: {title}")
    elif status in (BuildStatus.REJECTED, "rejected"):
        title = Text(t"{BUILD_STATUSES[BuildStatus.REJECTED]}: {title}")
    needs_verification = (
        build.details_need_verification
        if isinstance(build, RecordHolderSummary | PublicBuildSummary)
        else build.ai_generated
    )
    return title + " 🤖" if needs_verification else title
