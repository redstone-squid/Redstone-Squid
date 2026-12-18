"""Shared notification summaries and details for DMs and the inbox."""

from squid.bot.catalogue.build_label import build_label
from squid.core.conversations.domain import EventKind
from squid.core.conversations.reasons import REASONS
from squid.core.i18n import tr
from squid.core.notifications.domain import NotificationKind, NotificationMessage
from squid.core.records.domain.events import FrontierGainKind, PublishedPerformance
from squid_i18n import Text, discord_markup, md_tr, strikethrough

_EXCERPT = 1000
"""Characters of a message a DM quotes. Escaping can grow it, so this leaves room under Discord's 2000."""


def notification_summary(message: NotificationMessage) -> Text:
    if message.build is None:
        build = tr(t"notifications-build = A build")
    else:
        build_id = message.build.id
        build = tr(t"notifications-build-number = Build #{build_id!s}")
        if message.build.catalogue_name is not None:
            build = Text(t"{build} · {build_label(message.build)}")
    match message.kind:
        case NotificationKind.BUILD_CONFIRMED:
            return tr(t"notifications-confirmed-summary = {build} was approved.")
        case NotificationKind.BUILD_DENIED:
            return tr(t"notifications-denied-summary = {build} was rejected.")
        case NotificationKind.SEARCH_MATCH:
            return tr(t"notifications-match = {build} matches a saved search.")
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
                return tr(t"notifications-frontier-summary = Record results changed for {build}.")
            return tr(t"notifications-record-holder = {build} is now a record holder.")
        case NotificationKind.RECORD_RETIRED:
            return tr(t"notifications-retired-titles = No eligible builds remain for the following titles.")
        case NotificationKind.CASE_UPDATE | NotificationKind.STAFF_CASE_REPLY:
            assert message.entry is not None
            author = message.entry.author
            match message.entry.event:
                case EventKind.CHANGES_REQUESTED:
                    return tr(t"notifications-case-changes = Staff asked for changes to {build}.")
                case EventKind.APPROVED:
                    return tr(t"notifications-case-edit-approved = Your edit to {build} was approved.")
                case EventKind.REJECTED:
                    return tr(t"notifications-case-edit-rejected = Your edit to {build} was rejected.")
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
    """Show record names without letting large record groups overwhelm a message.

    A case entry adds its reasons and the start of its message, quoted.
    """
    lines: list[Text] = [notification_summary(message)]
    if (entry := message.entry) is not None:
        if titles := [REASONS[code].title for code in entry.reasons if code in REASONS]:
            reasons = Text.join(", ", titles)
            lines.append(md_tr(t"notifications-case-reasons = **Reasons:** {reasons}"))
        body = entry.body or ""
        excerpt = body if len(body) <= _EXCERPT else body[: _EXCERPT - 1] + "…"
        lines.extend(discord_markup("> ") + line for line in excerpt.splitlines() if line.strip())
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
                performances = [strikethrough(_performance_text(former)) for former in gain.displaced[:2]]
                if len(gain.displaced) > 2:
                    performances.append(Text("…"))
                displaced = Text.join(", ", performances)
                lines.append(tr(t"notifications-frontier-displaced = Displaced {displaced}"))
        if (extra := len(record.frontier_gains) - 2) > 0:
            lines.append(tr(t"notifications-more-points = …and {extra} more frontier points."))
    if len(message.records) > 5:
        lines.append(Text("…"))
    return Text.join("\n", lines)
