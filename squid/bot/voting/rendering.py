"""Render vote snapshots into cards without fetching or editing Discord messages."""

import dataclasses
import json
from collections.abc import Callable, Mapping, Sequence
from typing import cast

from pydantic import TypeAdapter
from whenever import Instant

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.catalogue.build_label import build_reference
from squid.bot.catalogue.build_records import BuildRecords
from squid.bot.submission.parse import format_dimensions
from squid.bot.submission.ui.expandable_size import expansion_summary, tile_summary
from squid.bot.ui import render_payload, truncate_display_text, user_inline_text
from squid.bot.voting.controls import vote_controls
from squid.bot.voting.poll_display import (
    CHOICE_VOTER_LIMIT,
    VOTES_ANONYMOUS,
    poll_card,
    poll_choices,
    poll_deadline,
    poll_options,
    poll_tally,
    poll_turnout,
    poll_weights,
    voting_instructions,
)
from squid.core.builds.application.durations import TimeUnit
from squid.core.builds.application.edit_values import DRAFT_FILE_EDIT
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.measurements import DoorMeasurements
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.builds.models import Build
from squid.core.conversations.domain import ReviewVersion
from squid.core.conversations.reasons import REASONS
from squid.core.i18n import tr
from squid.core.records.application.preview import RecordPreview
from squid.core.submissions.domain.build_edit import DraftFileEdit
from squid.core.vocabulary import BUILD_KINDS
from squid.core.voting.domain import (
    BuildEditVoteTarget,
    VoteMessage,
    Voter,
    VoteSessionSnapshot,
    VoteStatus,
)
from squid_i18n import NUMBER, Text, md_tr
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

_TILE = TypeAdapter(DoorMeasurements)


IMPACT_LINES = 2
"""Records a review card names. Check record impact lists the rest."""


def render_build_review(
    card: ui.LayoutNode[ComponentsV2Target, Request],
    snapshot: VoteSessionSnapshot,
    guild_id: int | None,
    submission_url: str | None = None,
    emoji_is_usable: Callable[[str], bool] = lambda _emoji: True,
    impact: RecordPreview | None = None,
    versions: Sequence[ReviewVersion] = (),
) -> sd.messages.payload.MessagePayload:
    """Compose a build card with the review vote state beneath it.

    The card arrives as IR rather than as a built container so the whole post is solved in
    one pass: the vote text competes for the display budget instead of being appended to an
    already-solved card and overflowing it. *impact* adds the records approval would change,
    and *versions* what the latest version changed.
    """
    # The vote state is Never: a review whose tallies were trimmed away is worse than a
    # review whose build description was.
    state: list[ui.LayoutNode[ComponentsV2Target, Request]] = [ui.divider().keep_with_next()]
    # An edit that changes no record says nothing; a new build that takes none is worth knowing.
    if impact is not None and (impact.records or impact.left or impact.missing_fields or not impact.compared):
        state.append(ui.heading(tr(t"record-impact-heading = If approved"), level=3).keep_with_next())
        summary = BuildRecords(impact).summary(IMPACT_LINES)
        # Its nodes are typed for the bot's own requests, but a summary has no controls to receive one.
        state.extend(cast("ui.LayoutNode[ComponentsV2Target, Request]", node) for node in summary if node)
    if snapshot.status == "closed":
        result_label = {
            "approved": tr(t"vote-card-approved = Approved"),
            "denied": tr(t"vote-card-denied = Denied"),
            "cancelled": tr(t"vote-card-no-decision = Closed without a decision"),
            "pending": tr(t"vote-card-no-decision = Closed without a decision"),
        }[snapshot.result]
        final_score = format(snapshot.net_votes, "+g")
        if snapshot.decided_by_staff:
            state.append(
                ui.paragraph(md_tr(t"vote-card-staff-result = ### {result_label} by staff · score {final_score}"))
            )
        else:
            state.append(ui.paragraph(md_tr(t"vote-card-result = ### {result_label} · final score {final_score}")))
    else:
        progress = _threshold_progress(snapshot)
        state.append(ui.paragraph(md_tr(t"vote-card-review-heading = ### Review vote\n    {progress}")))
    if given := snapshot.denial_reasons():
        # A code can outlive the reason it named.
        titles = [
            tr(t"vote-card-reason = {title} ({count})")
            for code, count in given.items()
            if code in REASONS
            for title in [REASONS[code].title]
        ]
        reasons = Text.join(", ", titles)
        state.append(ui.paragraph(md_tr(t"vote-card-reasons = **Why people denied:** {reasons}")))
    if snapshot.is_open and len(versions) > 1:
        number = versions[-1].number
        fields = Text.join(", ", [_edit_field_label(change.field) for change in versions[-2].since])
        state.append(ui.paragraph(md_tr(t"vote-card-version = **Changed in version {number}:** {fields}")))
    # Once the vote closes, only its author and reviewers may open the submission.
    if submission_url and snapshot.is_open:
        state.append(ui.paragraph(md_tr(t"vote-card-submission-link = [View submission]({submission_url})")))
    if snapshot.is_open:
        state.append(ui.note(VOTES_ANONYMOUS))
    # Add vote state to the card's children to keep one container and one shared
    # display budget for build fields and voting instructions.
    if isinstance(card, ui.semantic.Section):
        post: ui.LayoutNode[ComponentsV2Target, Request] = dataclasses.replace(card, children=(*card.children, *state))
    else:
        # Other node types have no container children to extend.
        post = ui.stack(card, *state)
    return render_payload([post, *vote_controls(snapshot, guild_id, emoji_is_usable=emoji_is_usable)])


def render_build_edit(
    build: Build, target: BuildEditVoteTarget, nominations: Sequence[tuple[str, str]] = ()
) -> ui.semantic.Section[ComponentsV2Target, Request]:
    """Compose a proposed edit: the build it changes, the submitter's reason, then each change.

    `nominations` pairs each credit that approval would link to an account with the account's name.
    Only the change list may shrink; the full diff is on the submission's web page.
    """
    lines = [
        ui.md(t"**{_edit_field_label(field)}**: {before} → {after}")
        for field, before, after in target.changes
        for before, after in [_edit_values(field, before, after)]
    ]
    lines += [
        md_tr(t"build-edit-links-account = **Links credit**: {credit} → {account}")
        for credit, account in ((user_inline_text(name), user_inline_text(owner)) for name, owner in nominations)
    ]
    reason = (ui.quote(user_inline_text(target.comment)).truncate(),) if target.comment else ()
    return ui.section(
        ui.paragraph(ui.md(t"**{build_reference(build)}**")),
        *reason,
        ui.paragraph(Text.join("\n", lines)).truncate(),
        title=tr(t"build-edit-vote-title = Proposed edit"),
        accent=None,
    )


def _edit_field_label(field: str) -> Text:
    """Name a field of the build edit document; an `_approximate` flag is named after its value."""
    if field.endswith("_approximate"):
        base = _edit_field_label(field.removesuffix("_approximate"))
        return tr(t"build-edit-field-approximate = {base} is approximate")
    labels = {
        "category": tr(t"build-edit-field-category = Build kind"),
        "display_name": tr(t"build-edit-field-display-name = Name"),
        "description": tr(t"build-edit-field-description = Description"),
        "credits": tr(t"build-edit-field-credits = Credits"),
        "dimensions": tr(t"build-edit-field-dimensions = Build dimensions"),
        "door_dimensions": tr(t"build-edit-field-door-dimensions = Door size"),
        "parameterization": tr(t"build-edit-field-expansion = Other sizes"),
        "tile": tr(t"build-edit-field-tile = One tile"),
        "reported_volume": tr(t"build-edit-field-reported-volume = Volume"),
        "normal_opening_time": tr(t"build-edit-field-opening = Opening time"),
        "normal_closing_time": tr(t"build-edit-field-closing = Closing time"),
        "visible_opening_time": tr(t"build-edit-field-visible-opening = Visible opening time"),
        "visible_closing_time": tr(t"build-edit-field-visible-closing = Visible closing time"),
        "version_spec": tr(t"build-edit-field-versions = Versions"),
        "links": tr(t"build-edit-field-links = Links"),
        "details_verified": tr(t"build-edit-field-verified = Details checked"),
        "draft_files": tr(t"build-edit-field-files = Files"),
        "media": tr(t"build-edit-field-media = Images and videos"),
    }
    return labels.get(field) or Text(field.replace("_", " ").capitalize())


def _edit_values(field: str, before: object, after: object) -> tuple[Text, Text]:
    """Format both sides of a change alike; timings share one unit so they compare at a glance."""
    if field.endswith("_time") and isinstance(before, int | None) and isinstance(after, int | None):
        unit = TimeUnit.for_timings((before, after))
        return (
            Text("—") if before is None else unit.text(before),
            Text("—") if after is None else unit.text(after),
        )
    return _edit_value(field, before), _edit_value(field, after)


def _edit_value(field: str, value: object) -> Text:
    if field == "version_spec" and isinstance(value, dict):
        return Text(str(VersionSpec.from_json(value)))
    if value is None or value == [] or value == "":
        return Text("—")
    if field == "draft_files":
        return _file_edit_summary(DRAFT_FILE_EDIT.validate_python(value))
    if isinstance(value, bool):
        return tr(t"vote-card-yes = Yes") if value else tr(t"vote-card-no = No")
    if field.endswith("dimensions") and isinstance(value, list) and len(value) == 3:
        return Text(format_dimensions(tuple(side if isinstance(side, int) else None for side in value)))
    if field == "parameterization":
        return expansion_summary(ExpansionFormulas.model_validate(value))
    if field == "category" and isinstance(value, str):
        return BUILD_KINDS[BuildKind(value)]
    if field == "tile":
        return tile_summary(_TILE.validate_python(value))
    if field == "reported_volume" and isinstance(value, int):
        return tr(t"build-edit-volume = {value} blocks")
    if isinstance(value, list) and all(isinstance(item, dict) for item in value):
        # Credits name people and links carry a URL; other entries fall back to JSON below.
        names = [name for item in value if isinstance(name := item.get("name") or item.get("url"), str)]
        if len(names) == len(value):
            return user_inline_text(truncate_display_text(", ".join(names), 140))
    if isinstance(value, list) and all(isinstance(item, str | int) for item in value):
        return user_inline_text(truncate_display_text(", ".join(map(str, value)), 140))
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return user_inline_text(truncate_display_text(text, 140))


def _file_edit_summary(files: DraftFileEdit) -> Text:
    """Say what an edit does to a build's files, briefly; the submission's page has the details."""
    selection = files.selection
    added = len(files.media) + len(files.schematics)
    removed = len(selection.remove_media) + len(selection.remove_schematics)
    parts = []
    if added:
        parts.append(tr(t"build-edit-files-added = {NUMBER(added)} added"))
    if removed:
        parts.append(tr(t"build-edit-files-removed = {NUMBER(removed)} removed"))
    if selection.sharing:
        parts.append(tr(t"build-edit-files-sharing = schematic sharing changed"))
    if selection.launches:
        parts.append(tr(t"build-edit-files-launches = steps to start it changed"))
    return Text.join(", ", parts)


def _threshold_progress(snapshot: VoteSessionSnapshot) -> Text:
    """Describe an open threshold vote: its net score and where it closes, its votes, then when staff step in.

    The session closes on the net score, so the card leads with that rather than with
    each side's total, which would suggest either side races to its own threshold. The
    quorum is mentioned only while it is unmet.
    """
    # Threshold kinds always carry thresholds; only generic polls leave them unset.
    thresholds = snapshot.thresholds
    assert thresholds is not None
    net = format(snapshot.net_votes, "+g")
    pass_score = format(thresholds.pass_threshold, "+d")
    fail_score = format(thresholds.fail_threshold, "+d")
    upvotes = format(snapshot.upvotes, "g")
    downvotes = format(snapshot.downvotes, "g")
    votes = tr(t"vote-card-review-votes = {upvotes} accept · {downvotes} deny")
    if (missing := thresholds.quorum - len(snapshot.selections)) > 0:
        votes = tr(
            t"""vote-card-review-quorum = {{ {NUMBER(missing)} ->
                [one] {votes} · {NUMBER(missing)} more voter needed
               *[other] {votes} · {NUMBER(missing)} more voters needed
            }}"""
        )
    lines = [
        md_tr(t"vote-card-review-score = **Score {net}** · passes at {pass_score}, fails at {fail_score}"),
        votes,
    ]
    if snapshot.staff_review_at is not None:
        due = ui.timestamp(snapshot.staff_review_at.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)
        lines.append(tr(t"vote-card-review-staff = Staff review due {due}"))
    return Text.join("\n", lines)


def render_generic_poll(
    snapshot: VoteSessionSnapshot,
    discord_ids: Mapping[Voter, int] = {},
    poll_url: str | None = None,
) -> sd.messages.payload.MessagePayload:
    """Render a user-created poll, honouring its visibility setting.

    *discord_ids* maps the author and voters to the snowflakes to mention them by; anyone
    it omits, such as an account without a Discord identity, is not named. An open poll carries its
    own close control; a closed one stays readable as a record. *poll_url* links to the poll's
    page on the website, if it has one.
    """
    poll = snapshot.poll
    assert poll is not None
    author = discord_ids.get(Voter.account(snapshot.author_account_id))
    edited = None
    if poll.edited_at is not None:
        when = ui.timestamp(poll.edited_at.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)
        edited = ui.note(tr(t"vote-card-poll-edited = Edited {when}"))
    choices = ui.ref()
    card = poll_card(
        poll.question,
        poll.description,
        author,
        edited,
        *_poll_body(snapshot, discord_ids, choices),
        poll_weights(poll.role_weights),
    )
    if not (snapshot.names_voters and snapshot.selections):
        return render_payload([card, *vote_controls(snapshot, poll_url=poll_url)])
    crowded = max(snapshot.raw_tallies().values()) > CHOICE_VOTER_LIMIT

    def controls(ctx: ui.LayoutContext) -> Sequence[ui.semantic.Actions]:
        see_voters = crowded or ctx.plan[choices].shortened
        return vote_controls(snapshot, poll_url=poll_url, see_voters=see_voters)

    return render_payload([card, ui.context(controls)])


def render_poll_result(snapshot: VoteSessionSnapshot, card: VoteMessage | None) -> sd.messages.payload.MessagePayload:
    """Announce who won a closed poll, linking to the card with the full tally if it still exists."""
    poll = snapshot.poll
    assert poll is not None
    return render_payload(
        [
            ui.section(
                ui.paragraph(_poll_outcome(snapshot)),
                ui.note(poll_turnout(snapshot)),
                card is not None and ui.action_row(ui.link(tr(t"vote-result-open = Full results"), card.jump_url)),
                title=ui.heading(ui.plain(poll.question)),
            )
        ]
    )


def _poll_body(
    snapshot: VoteSessionSnapshot, discord_ids: Mapping[Voter, int], listed: ui.Ref
) -> Sequence[ui.Conditional[ui.LayoutNode[ComponentsV2Target, Request]]]:
    """The poll's outcome or status, then its choices, then when it closes and how to vote."""
    poll = snapshot.poll
    assert poll is not None
    choices = poll_options(snapshot)
    match snapshot.status:
        case VoteStatus.VOID:
            return [
                ui.status(tr(t"vote-card-poll-void = Poll cancelled.")),
                poll_choices(choices, ref=listed),
            ]
        case VoteStatus.REVIEW:
            return [
                ui.status(tr(t"vote-card-poll-paused = Awaiting staff review. Some votes couldn't be counted.")),
                poll_choices(choices, ref=listed),
            ]
        case VoteStatus.COUNTING:
            return [
                ui.status(tr(t"vote-card-poll-counting = Counting votes…")),
                poll_choices(choices, ref=listed),
            ]
        case VoteStatus.OPEN:
            closes = poll_deadline(poll.deadline)
            return [
                poll_tally(snapshot, discord_ids, ref=listed)
                if snapshot.shows_tallies
                else poll_choices(choices, ref=listed),
                ui.divider(),
                ui.paragraph(Text.join(" · ", (poll_turnout(snapshot), closes)) if snapshot.shows_tallies else closes),
                voting_instructions(
                    poll.visibility, multiple_choice=poll.multiple_choice, winner_count=poll.winner_count
                ),
            ]
        case VoteStatus.CLOSED:
            footer = [
                *([poll_turnout(snapshot)] if snapshot.selections else []),
                *([_closing_time(ended, poll.deadline)] if (ended := poll.voting_ended_at) is not None else []),
            ]
            return [
                ui.paragraph(_poll_outcome(snapshot)),
                poll_tally(snapshot, discord_ids, ref=listed),
                bool(footer) and ui.divider(),
                bool(footer) and ui.note(Text.join(" · ", footer)),
            ]


def _closing_time(ended_at: Instant, deadline: Instant) -> Text:
    """When a poll closed. One that closed well after its deadline, such as after a review, says when it was due."""
    ended = ui.timestamp(ended_at.to_stdlib(), style=ui.semantic.TimeStyle.RELATIVE)
    closed = tr(t"vote-card-poll-ended = Closed {ended}")
    if (ended_at - deadline).total("minutes") < 15:
        return closed
    due = ui.timestamp(deadline.to_stdlib())
    return tr(t"vote-card-poll-due = {closed} · Originally scheduled for {due}")


def _poll_outcome(snapshot: VoteSessionSnapshot) -> Text:
    """Say who won, briefly enough that the card never has to search for a cut that fits."""
    poll = snapshot.poll
    assert poll is not None
    leading = snapshot.leading_options()
    count = len(leading)
    if not leading:
        return tr(t"vote-card-poll-nobody = No votes cast.")
    if poll.winner_count == 1 and count > 3:
        return tr(t"vote-card-poll-tied-many = {count}-way tie")
    # Long lists get shorter names, so ten winners take no more room than three.
    limit = 300 // max(count, 3)
    names = [ui.md(t"**{truncate_display_text(option.label or option.id, limit)}**") for option in leading]
    nominees = Text.join(", ", names)
    if count == 1:
        winner = names[0]
        return tr(t"vote-card-poll-won = Winner: {winner}")
    if poll.winner_count == 1:
        return tr(t"vote-card-poll-tied = Tie: {nominees}")
    if count > poll.winner_count:
        expected = poll.winner_count
        return tr(
            t"vote-card-poll-won-shared = Winners: {nominees}. A tie for the final spot means {count} winners instead of {expected}."
        )
    return tr(t"vote-card-poll-won-several = Winners: {nominees}")
