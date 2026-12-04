"""The record titles associated with a catalogue build."""

from dataclasses import dataclass
from datetime import datetime

from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.records.domain import RecordCriterion
from squid.core.versions.domain import Edition, ReleaseRange


@dataclass(frozen=True, slots=True)
class BuildTitle:
    """A title a build holds, ties or held, listed once across its scopes.

    `all_time`, `aliases` and `releases` are the scopes where the build has this
    standing now; a former title has none. `aliases` names the version aliases whose
    release it holds, such as `up_to_date`. `since` is when its current holding began
    and `until` when a former holding ended, both all-time when the build held it there.
    `retired` means no build competes for the title any more.
    """

    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    edition: Edition
    all_time: bool = False
    aliases: tuple[str, ...] = ()
    releases: tuple[ReleaseRange, ...] = ()
    since: datetime | None = None
    until: datetime | None = None
    retired: bool = False


@dataclass(frozen=True, slots=True)
class BuildRecords:
    held: tuple[BuildTitle, ...] = ()
    former: tuple[BuildTitle, ...] = ()
    tied: tuple[BuildTitle, ...] = ()
