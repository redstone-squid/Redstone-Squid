"""Shared notification summaries and details for DMs and the inbox."""

from squid.bot.catalogue.build_label import build_label
from squid.core.i18n import tr
from squid.core.notifications.domain import NotificationKind, NotificationMessage
from squid.core.records.domain.events import FrontierGainKind, PublishedPerformance
from squid_i18n import Text, md_tr


def notification_summary(message: NotificationMessage) -> Text:
    if message.build is None:
        build = tr(t"notifications-build = A build")
    else:
        build_id = message.build.id
        build = tr(t"notifications-build-number = Build #{build_id!s}")
        if message.build.catalogue_name is not None:
            build = Text(t"{build} · {build_label(message.build)}")
    count = len(message.records)
    match message.kind:
        case NotificationKind.BUILD_CONFIRMED:
            return tr(t"notifications-confirmed-summary = {build} was approved.")
        case NotificationKind.BUILD_DENIED:
            return tr(t"notifications-denied-summary = {build} was rejected.")
        case NotificationKind.CREATOR_BUILD_CONFIRMED:
            return tr(t"notifications-creator-summary = {build} by a creator you follow was approved.")
        case NotificationKind.DRAFT_SHARED:
            if message.draft is not None and message.draft.title:
                title = message.draft.title
                return md_tr(
                    t"notifications-draft-shared-titled = You were invited to edit the build draft **{title}**."
                )
            return tr(t"notifications-draft-shared = You were invited to edit a build draft.")
        case NotificationKind.STAFF_BUILD_SUBMITTED:
            return tr(t"notifications-review-summary = {build} is awaiting staff review.")
        case NotificationKind.RECORD_GAINED:
            if any(record.frontier_gains for record in message.records):
                return tr(t"notifications-frontier-summary = Record standings changed for {build}.")
            return tr(t"""
                notifications-record-summary = {{ $count ->
                    [one] {build} gained {count} record.
                   *[other] {build} gained {count} records.
                }}
            """)
        case NotificationKind.RECORD_RETIRED:
            return tr(t"""
                notifications-retired-summary = {{ $count ->
                    [one] A record you follow no longer has any eligible builds.
                   *[other] {count} records you follow no longer have any eligible builds.
                }}
            """)


def _performance_text(point: PublishedPerformance) -> Text:
    volume = point.volume
    ticks = point.timings[0] if point.timings else None
    if volume is None:
        return tr(t"notifications-frontier-unknown-volume = Volume unknown · {ticks} gt")
    if ticks is None:
        return tr(t"notifications-frontier-unknown-timing = {volume} blocks · Timing unknown")
    return tr(t"notifications-frontier-performance = {volume} blocks · {ticks} gt")


def notification_details(message: NotificationMessage) -> Text:
    """Show record names without letting large record groups overwhelm a message."""
    lines: list[Text] = [notification_summary(message)]
    for record in message.records[:5]:
        label = record.catalogue_name.inline if record.catalogue_name else record.historical_label
        if title := " ".join((label or "").split()):
            title = title if len(title) <= 120 else title[:119] + "…"
            lines.append(md_tr(t"notifications-record-detail = • {title}"))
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
                performances = [_performance_text(former) for former in gain.displaced[:2]]
                if len(gain.displaced) > 2:
                    performances.append(Text("…"))
                displaced = Text.join(", ", performances)
                lines.append(tr(t"notifications-frontier-displaced = Displaced {displaced}"))
        if (extra := len(record.frontier_gains) - 2) > 0:
            lines.append(tr(t"notifications-more-points = …and {extra} more frontier points."))
    if (remaining := len(message.records) - 5) > 0:
        lines.append(tr(t"notifications-more-records = …and {remaining} more records."))
    return Text.join("\n", lines)
