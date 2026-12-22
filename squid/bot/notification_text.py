"""Shared notification summaries and details for DMs and the inbox."""

from squid.core.conversations.domain import EventKind
from squid.core.conversations.reasons import REASONS
from squid.core.i18n import tr
from squid.core.notifications.domain import NotificationKind, NotificationMessage, NotifiedBuild, NotifiedRecord
from squid.core.records.domain.events import FrontierGainKind, PublishedPerformance
from squid_i18n import Text, discord_markup, md_tr, strikethrough

_EXCERPT = 1000
"""Characters of a message a DM quotes. Escaping can grow it, so this leaves room under Discord's 2000."""


_RETIRED_SHOWN = 3


def _build_name(build: NotifiedBuild) -> Text:
    if build.given_name is not None:
        return Text(build.given_name)
    if build.catalogue_name is not None:
        return Text(build.catalogue_name.inline)
    build_id = build.id
    return tr(t"notifications-build-number = Build #{build_id!s}")


def _records_text(records: tuple[NotifiedRecord, ...]) -> Text:
    record = records[0].title
    return tr(t"notifications-records-and-others = {record} and others") if len(records) > 1 else Text(record)


def notification_summary(message: NotificationMessage) -> Text:
    """Say what happened, then to what, so a label cut to Discord's limit keeps the news."""
    build = tr(t"notifications-build = A build") if message.build is None else _build_name(message.build)
    match message.kind:
        case NotificationKind.BUILD_CONFIRMED:
            return tr(t"notifications-confirmed-summary = Approved: {build}")
        case NotificationKind.BUILD_DENIED:
            return tr(t"notifications-denied-summary = Rejected: {build}")
        case NotificationKind.SEARCH_MATCH:
            return tr(t"notifications-match = Matches a saved search: {build}")
        case NotificationKind.CREATOR_BUILD_CONFIRMED:
            return tr(t"notifications-creator-summary = New build by a creator you follow: {build}")
        case NotificationKind.DRAFT_SHARED:
            if message.draft is not None and message.draft.title:
                title = message.draft.title
                return md_tr(
                    t"notifications-draft-shared-titled = You were invited to edit the build draft **{title}**."
                )
            return tr(t"notifications-draft-shared = You were invited to edit a build draft.")
        case NotificationKind.STAFF_BUILD_SUBMITTED:
            return tr(t"notifications-review-summary = Awaiting review: {build}")
        case NotificationKind.RECORD_GAINED:
            records = _records_text(message.records)
            if message.records[0].frontier_gains:
                return tr(t"notifications-records-updated = Record updated: {records}")
            return tr(t"notifications-records-gained = New record: {records}")
        case NotificationKind.RECORD_RETIRED:
            records = _records_text(message.records)
            return tr(t"notifications-records-retired = No eligible builds left: {records}")
        case NotificationKind.CASE_UPDATE | NotificationKind.STAFF_CASE_REPLY:
            assert message.entry is not None
            author = message.entry.author
            match message.entry.event:
                case EventKind.CHANGES_REQUESTED:
                    return tr(t"notifications-case-changes = Staff asked for changes to {build}.")
                case EventKind.APPROVED:
                    return tr(t"notifications-case-edit-approved = Edit approved: {build}")
                case EventKind.REJECTED:
                    return tr(t"notifications-case-edit-rejected = Edit rejected: {build}")
                case _ if author is not None:
                    return md_tr(t"notifications-case-reply = **{author}** wrote about {build}.")
                case _ if message.kind is NotificationKind.CASE_UPDATE:
                    return tr(t"notifications-case-reply-staff = Staff wrote about {build}.")
                case _:
                    return tr(t"notifications-case-reply-submitter = The submitter wrote about {build}.")


def _performance_text(point: PublishedPerformance) -> Text:
    volume = point.volume
    ticks = point.timings[0] if point.timings else None
    if volume is None:
        return tr(t"notifications-frontier-unknown-volume = Volume unknown · {ticks} gt")
    if ticks is None:
        return tr(t"notifications-frontier-unknown-timing = {volume} blocks · Timing unknown")
    return tr(t"notifications-frontier-performance = {volume} blocks · {ticks} gt")


def notification_details(message: NotificationMessage) -> Text:
    """Add what a reader needs before deciding to open the notification.

    A case entry adds its reasons and the start of its message, quoted. A gained record adds
    its holder's given name and frontier points; the other gained records go unnamed because
    they are mostly narrower versions of the first. Retired records are unrelated, so several
    are listed.
    """
    lines: list[Text] = [notification_summary(message)]
    if (entry := message.entry) is not None:
        if titles := [REASONS[code].title for code in entry.reasons if code in REASONS]:
            reasons = Text.join(", ", titles)
            lines.append(md_tr(t"notifications-case-reasons = **Reasons:** {reasons}"))
        body = entry.body or ""
        excerpt = body if len(body) <= _EXCERPT else body[: _EXCERPT - 1] + "…"
        lines.extend(discord_markup("> ") + line for line in excerpt.splitlines() if line.strip())
    if message.kind is NotificationKind.RECORD_RETIRED and len(message.records) > 1:
        for record in message.records[:_RETIRED_SHOWN]:
            title = record.title
            lines.append(md_tr(t"notifications-record-detail = • {title}"))
        if len(message.records) > _RETIRED_SHOWN:
            lines.append(Text("…"))
    if message.kind is NotificationKind.RECORD_GAINED:
        if message.build is not None and (holder := message.build.given_name):
            lines.append(tr(t"notifications-record-held-by = Held by {holder}"))
        record = message.records[0]
        for gain in record.frontier_gains[:2]:
            performance = _performance_text(gain.point)
            match gain.kind:
                case FrontierGainKind.IMPROVED:
                    lines.append(tr(t"notifications-frontier-improved = New frontier point · {performance}"))
                case FrontierGainKind.RESTORED:
                    lines.append(tr(t"notifications-frontier-restored = Now on the frontier · {performance}"))
                case FrontierGainKind.ATTRIBUTED:
                    lines.append(tr(t"notifications-frontier-attributed = Holder credit updated · {performance}"))
            if gain.displaced:
                performances = [strikethrough(_performance_text(former)) for former in gain.displaced[:2]]
                if len(gain.displaced) > 2:
                    performances.append(Text("…"))
                displaced = Text.join(", ", performances)
                lines.append(tr(t"notifications-frontier-displaced = Displaced {displaced}"))
        if (extra := len(record.frontier_gains) - 2) > 0:
            lines.append(tr(t"notifications-more-points = …and {extra} more frontier points."))
    return Text.join("\n", lines)
