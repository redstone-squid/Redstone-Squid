"""Shared notification summaries and details for DMs and the inbox."""

import squid_ui as ui
from squid.core.builds.application.durations import TimeUnit
from squid.core.builds.domain.models import BuildKind
from squid.core.conversations.domain import EventKind
from squid.core.conversations.reasons import REASONS
from squid.core.i18n import tr
from squid.core.notifications.domain import NotificationKind, NotificationMessage, NotifiedBuild
from squid.core.records.application.metrics import RecordMetric
from squid.core.records.domain.events import FrontierGainKind
from squid.core.records.domain.frontier import Performance
from squid.core.records.domain.models import RecordVersionShortcut
from squid.core.vocabulary import VERSION_SCOPES
from squid_i18n import Text, discord_markup, md_tr, strikethrough

_EXCERPT = 1000
"""Characters of a message a DM quotes. Escaping can grow it, so this leaves room under Discord's 2000."""


_RECORDS_SHOWN = 3


def _build_name(build: NotifiedBuild, *, opening: bool) -> Text:
    if build.given_name is not None:
        return Text(build.given_name)
    if build.catalogue_name is not None:
        return Text(build.catalogue_name.reference if opening else build.catalogue_name.inline)
    build_id = build.id
    return tr(t"notifications-build-number = Build #{build_id!s}")


def _record_event(message: NotificationMessage) -> Text:
    several = len(message.records) > 1
    if move := message.transition:
        alias = VERSION_SCOPES[RecordVersionShortcut.UP_TO_DATE] if move.alias == "up_to_date" else move.alias
        previous, current, count = move.previous, move.current, len(message.records)
        return tr(
            t"notifications-record-transition = {alias} moved from {previous} to {current} · Records changed: {count}"
        )
    if message.kind is NotificationKind.RECORD_RETIRED:
        return tr(t"notifications-records-retired = No eligible builds left")
    if all(record.frontier_gains for record in message.records):
        if several:
            return tr(t"notifications-records-updated = Records updated")
        return tr(t"notifications-record-updated = Record updated")
    if several:
        return tr(t"notifications-records-gained = New records")
    return tr(t"notifications-record-gained = New record")


def notification_summary(message: NotificationMessage, *, opening: bool = True) -> Text:
    """Say what happened, then to what, so a label cut to Discord's limit keeps the news.

    `opening` adds an opening too complex for the build's title.
    """
    build = (
        tr(t"notifications-build = A build") if message.build is None else _build_name(message.build, opening=opening)
    )
    match message.kind:
        case NotificationKind.BUILD_CONFIRMED:
            return tr(t"notifications-confirmed-summary = Approved: {build}")
        case NotificationKind.BUILD_DENIED:
            return tr(t"notifications-denied-summary = Rejected: {build}")
        case NotificationKind.SEARCH_MATCH:
            return tr(t"notifications-match = Matches a saved search: {build}")
        case NotificationKind.CREATOR_BUILD_CONFIRMED:
            return tr(t"notifications-creator-summary = New build by a creator you follow: {build}")
        case NotificationKind.SUGGESTION_RESOLVED:
            assert message.suggestion is not None
            name, approved, total = message.suggestion.name, message.suggestion.approved, message.suggestion.total
            if not approved:
                return tr(t"notifications-suggestion-rejected = Your suggestion about {name} was declined.")
            return tr(
                t"notifications-suggestion-approved = Your suggestion about {name} · {approved} of {total} approved"
            )
        case NotificationKind.DRAFT_SHARED:
            if message.draft is not None and message.draft.title:
                title = message.draft.title
                return md_tr(
                    t"notifications-draft-shared-titled = You were invited to edit the build draft **{title}**."
                )
            return tr(t"notifications-draft-shared = You were invited to edit a build draft.")
        case NotificationKind.STAFF_BUILD_SUBMITTED:
            return tr(t"notifications-review-summary = Awaiting review: {build}")
        case NotificationKind.RECORD_GAINED | NotificationKind.RECORD_RETIRED | NotificationKind.RECORD_ALIAS_CHANGED:
            event, record = _record_event(message), message.records[0].title
            if len(message.records) > 1:
                return tr(t"notifications-record-event-others = {event}: {record} and others")
            return Text(t"{event}: {record}")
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


def _performance_text(point: Performance, build_kind: str | None) -> Text:
    volume = point.volume
    timing = point.timings[0] if point.timings else None
    if timing is None:
        return tr(t"notifications-frontier-unknown-timing = {volume} blocks · Timing unknown")
    speed = (
        Text(RecordMetric.from_pace(timing).display)
        if build_kind == BuildKind.FLYING_MACHINE
        else TimeUnit.GAME_TICKS.text(timing)
    )
    if volume is None:
        return tr(t"notifications-frontier-unknown-volume = Volume unknown · {speed}")
    return tr(t"notifications-frontier-performance = {volume} blocks · {speed}")


def notification_details(message: NotificationMessage) -> Text:
    """Say what happened and what a reader needs before deciding to open the notification."""
    return Text.join("\n", notification_lines(message))


def notification_lines(message: NotificationMessage) -> list[Text]:
    """Say what happened on the first line, then add its details.

    A case entry adds its reasons and the start of its message, quoted. Several records are
    listed one per line, and gained ones add their holder's given name and frontier points.
    """
    listed = len(message.records) > 1
    lines: list[Text] = [_record_event(message) if listed else notification_summary(message, opening=False)]
    named = message.build.catalogue_name if message.build and message.build.given_name is None else None
    if not message.records and named and named.opening:
        lines.append(ui.subtext(named.opening.summary()))
    if (entry := message.entry) is not None:
        if titles := [REASONS[code].title for code in entry.reasons if code in REASONS]:
            reasons = Text.join(", ", titles)
            lines.append(md_tr(t"notifications-case-reasons = **Reasons:** {reasons}"))
        body = entry.body or ""
        excerpt = body if len(body) <= _EXCERPT else body[: _EXCERPT - 1] + "…"
        lines.extend(discord_markup("> ") + line for line in excerpt.splitlines() if line.strip())
    if message.records and message.build is not None and (holder := message.build.given_name):
        lines.append(tr(t"notifications-record-held-by = Held by {holder}"))
    for record in message.records[:_RECORDS_SHOWN]:
        if listed:
            title = record.title
            lines.append(md_tr(t"notifications-record-detail = • {title}"))
        for gain in record.frontier_gains[:2]:
            performance = _performance_text(gain.point, record.build_kind)
            match gain.kind:
                case FrontierGainKind.IMPROVED:
                    lines.append(tr(t"notifications-frontier-improved = New frontier point · {performance}"))
                case FrontierGainKind.RESTORED:
                    lines.append(tr(t"notifications-frontier-restored = Now on the frontier · {performance}"))
                case FrontierGainKind.ATTRIBUTED:
                    lines.append(tr(t"notifications-frontier-attributed = Holder credit updated · {performance}"))
            if gain.displaced:
                performances = [
                    strikethrough(_performance_text(former, record.build_kind)) for former in gain.displaced[:2]
                ]
                if len(gain.displaced) > 2:
                    performances.append(Text("…"))
                displaced = Text.join(", ", performances)
                lines.append(tr(t"notifications-frontier-displaced = Displaced {displaced}"))
        if (extra := len(record.frontier_gains) - 2) > 0:
            lines.append(tr(t"notifications-more-points = …and {extra} more frontier points."))
    if len(message.records) > _RECORDS_SHOWN:
        lines.append(Text("…"))
    return lines
