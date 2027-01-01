"""Host-overridable framework labels and status messages.

Defaults are English. Applications supply localized TextLike values or callbacks
and own the corresponding translation catalogs. Form parsers and widgets use the
same wording contract as mounted controls.
"""

from collections.abc import Callable
from dataclasses import dataclass
from math import ceil

from squid_ui.content.text import Localization, TextLike, md
from squid_ui.context_keys import ContextKey


def _default_and_n_more(count: int) -> TextLike:
    return md(t"…and {count} more")


def _default_step_progress(step: int, steps: int) -> TextLike:
    return md(t"Step {step} of {steps}")


def _default_page_footer(page: int, pages: int) -> TextLike:
    return md(t"Page {page} of {pages}")


def _default_split_page_footer(part: int, parts: int) -> TextLike:
    return md(t"Page too big to fit \N{MIDDLE DOT} part {part} of {parts}")


def _default_range_footer(first: int, last: int) -> TextLike:
    return md(t"{first}\N{EN DASH}{last}")


def _default_approximate_total_footer(first: int, last: int, total: int) -> TextLike:
    return md(t"{first}\N{EN DASH}{last} of ~{total}")


def _default_total_range_footer(first: int, last: int, total: int) -> TextLike:
    return md(t"{first}\N{EN DASH}{last} of {total}")


def _default_page_option(page: int) -> TextLike:
    return md(t"Page {page}")


def _default_decided(label: TextLike) -> TextLike:
    return md(t"You chose {label}.")


def _default_try_again_in(seconds: float) -> TextLike:
    whole = max(1, ceil(seconds))
    unit = "second" if whole == 1 else "seconds"
    return md(t"Try again in {whole} {unit}.")


def _default_slot_count(count: int, capacity: int | None) -> TextLike:
    return md(t"{count}") if capacity is None else md(t"{count}/{capacity}")


def _default_approved_count(count: int, total: int) -> TextLike:
    return md(t"Approved: {count}/{total}")


def _default_form_text_minimum(minimum: int) -> TextLike:
    unit = "character" if minimum == 1 else "characters"
    return md(t"Enter at least {minimum} {unit}.")


def _default_form_text_maximum(maximum: int) -> TextLike:
    unit = "character" if maximum == 1 else "characters"
    return md(t"Enter no more than {maximum} {unit}.")


def _default_form_number_minimum(minimum: int | float) -> TextLike:
    return md(t"Enter a value of at least {minimum}.")


def _default_form_number_maximum(maximum: int | float) -> TextLike:
    return md(t"Enter a value no greater than {maximum}.")


def _default_form_duration_minimum(minimum: int | float) -> TextLike:
    unit = "second" if minimum == 1 else "seconds"
    return md(t"Enter a duration of at least {minimum} {unit}.")


def _default_form_duration_maximum(maximum: int | float) -> TextLike:
    unit = "second" if maximum == 1 else "seconds"
    return md(t"Enter a duration no longer than {maximum} {unit}.")


def _default_form_upload_minimum(minimum: int) -> TextLike:
    unit = "file" if minimum == 1 else "files"
    return md(t"Upload at least {minimum} {unit}.")


def _default_form_upload_maximum(maximum: int) -> TextLike:
    unit = "file" if maximum == 1 else "files"
    return md(t"Upload no more than {maximum} {unit}.")


def _default_form_date_minimum(value: str) -> TextLike:
    return md(t"Enter a date on or after {value}.")


def _default_form_date_maximum(value: str) -> TextLike:
    return md(t"Enter a date on or before {value}.")


def _default_form_time_minimum(value: str) -> TextLike:
    return md(t"Enter a time at or after {value}.")


def _default_form_time_maximum(value: str) -> TextLike:
    return md(t"Enter a time at or before {value}.")


def _default_form_datetime_minimum(value: str) -> TextLike:
    return md(t"Enter a date and time on or after {value}.")


def _default_form_datetime_maximum(value: str) -> TextLike:
    return md(t"Enter a date and time on or before {value}.")


def _default_form_scale_range(minimum: int | float, maximum: int | float) -> TextLike:
    return md(t"Choose a value from {minimum} to {maximum}.")


def _default_form_scale_integer(minimum: int | float, maximum: int | float) -> TextLike:
    return md(t"Choose a whole number from {minimum} to {maximum}.")


def _default_page_jump_range(pages: int) -> TextLike:
    return md(t"Enter a page from 1 to {pages}.")


def _default_tally_option(label: TextLike, count: int) -> TextLike:
    return md(t"{label} — {count}")


def _default_tally_voters(count: int) -> TextLike:
    unit = "voter" if count == 1 else "voters"
    return md(t"{count} {unit}")


def _default_agreement_participant(mark: str, display: TextLike) -> TextLike:
    return md(t"{mark} {display}")


def _default_collection_too_few(minimum: int) -> TextLike:
    unit = "entry" if minimum == 1 else "entries"
    return md(t"Add at least {minimum} {unit}.")


def _default_collection_too_many(maximum: int) -> TextLike:
    unit = "entry" if maximum == 1 else "entries"
    return md(t"Keep no more than {maximum} {unit}.")


def _default_multi_choice_selected(count: int) -> TextLike:
    return md(t"{count} selected")


def _default_multi_choice_too_few(minimum: int) -> TextLike:
    unit = "option" if minimum == 1 else "options"
    return md(t"Select at least {minimum} {unit}.")


def _default_multi_choice_too_many(maximum: int) -> TextLike:
    unit = "option" if maximum == 1 else "options"
    return md(t"Select no more than {maximum} {unit}.")


def _default_multi_choice_exclusive(group_label: TextLike) -> TextLike:
    return md(t"{group_label} cannot be combined with an exclusive group.")


@dataclass(frozen=True, slots=True)
class Chrome:
    """Framework wording shared by planners, navigation controls, and mounted interactions."""

    and_n_more: Callable[[int], TextLike] = _default_and_n_more
    """Spill line appended when a list shows fewer entries than it holds."""
    not_yours: TextLike = "These controls belong to someone else."
    """Ephemeral rejection shown when an author-locked control is used by another user."""
    session_ended: TextLike = "This session has ended."
    """Ephemeral rejection shown when a control on a finished mount is clicked anyway."""
    not_now: TextLike = "You can't do that right now."
    """Ephemeral rejection shown when an action's guard denies a press with no wording."""
    try_again_in: Callable[[float], TextLike] = _default_try_again_in
    """Denial wording when the guard said how long to wait; called with seconds."""
    working: TextLike = "Working…"
    """What a control with `BusySpec` says while its handler runs."""
    updates_paused: TextLike = "Live updates paused — press any control to resume."
    """Status shown before an interaction edit token expires and unattended refreshes pause."""
    session_expiring: TextLike = "This session is about to expire."
    """Status shown while an ephemeral session waits for an explicit renewal click."""
    continue_session: TextLike = "Continue Session"
    """Framework-owned action that renews an expiring ephemeral session."""
    screen_closed: TextLike = "This screen has closed."
    """Status shown above Continue when a screen times out or the bot restarts."""
    changed_elsewhere: TextLike = "Someone else changed this while you were working. Try again."
    """Wording for a shared-state conflict: what the action read moved before it committed."""
    sent_privately: TextLike = "Sent by direct message."
    """Channel confirmation after a reply was delivered by direct message."""
    dm_unavailable: TextLike = (
        "This reply is too private for a channel, and your direct messages "
        "are closed. Run the command in a direct message, or allow direct messages and retry."
    )
    """Channel notice when a private reply cannot be delivered by direct message."""
    previous: TextLike = "Previous"
    next: TextLike = "Next"
    older: TextLike = "Older"
    newer: TextLike = "Newer"
    back: TextLike = "Back"
    home: TextLike = "Home"
    close: TextLike = "Close"
    undo: TextLike = "Undo"
    redo: TextLike = "Redo"
    select_conversations: TextLike = "Select conversations"
    select_users: TextLike = "Select people"
    select_item: TextLike = "Choose an item"
    """Placeholder on the menu that opens one of several items."""
    selected: TextLike = "Selected"
    unavailable: TextLike = "Unavailable"
    on: TextLike = "On"
    off: TextLike = "Off"
    download: TextLike = "Download"
    image: TextLike = "Image"
    """Alternative text for an undescribed image where the frontend requires some."""
    spoiler: TextLike = "Spoiler"
    confirm: TextLike = "Confirm"
    cancel: TextLike = "Cancel"
    apply: TextLike = "Apply"
    save: TextLike = "Save"
    unsaved: TextLike = "Unsaved changes"
    search: TextLike = "Search"
    no_results: TextLike = "No results"
    no_entries: TextLike = "No entries"
    loading: TextLike = "Loading…"
    load_failed: TextLike = "Could not load entries."
    retry: TextLike = "Retry"
    entry_removed: TextLike = "Could not find that item."
    end_of_entries: TextLike = "No more entries in this direction."
    decided: Callable[[TextLike], TextLike] = _default_decided
    add: TextLike = "Add"
    edit: TextLike = "Edit"
    remove: TextLike = "Remove"
    move_up: TextLike = "Move up"
    move_down: TextLike = "Move down"
    review: TextLike = "Review"
    finish: TextLike = "Finish"
    continue_step: TextLike = "Continue"
    """Opens the current wizard step's form when more steps follow it."""
    step_progress: Callable[[int, int], TextLike] = _default_step_progress
    """A wizard's position; called with (step, steps), 1-based."""
    unanswered: TextLike = "Not answered yet"
    page_footer: Callable[[int, int], TextLike] = _default_page_footer
    """Small-text footer under paginated content; called with (page, pages), 1-based."""
    split_page_footer: Callable[[int, int], TextLike] = _default_split_page_footer
    """Footer under each part of a page too big to show at once; called with (part, parts), 1-based."""
    range_footer: Callable[[int, int], TextLike] = _default_range_footer
    """Visible 1-based item range for a source with known offsets."""
    approximate_total_footer: Callable[[int, int, int], TextLike] = _default_approximate_total_footer
    """Visible range and approximate source total."""
    total_range_footer: Callable[[int, int, int], TextLike] = _default_total_range_footer
    """Visible range and exact source total."""
    jump_to_page: TextLike = "Jump to a page"
    """Placeholder on the jump select a seekable paginator can offer."""
    page_option: Callable[[int], TextLike] = _default_page_option
    """One entry of that select; called with a 1-based page number."""
    waitlist: TextLike = "Waitlist"
    full: TextLike = "Full"
    slot_count: Callable[[int, int | None], TextLike] = _default_slot_count
    approve: TextLike = "Approve"
    withdraw: TextLike = "Withdraw"
    approved_count: Callable[[int, int], TextLike] = _default_approved_count
    form_invalid_boolean: TextLike = "Choose yes or no."
    form_required: TextLike = "This field is required."
    form_text_minimum: Callable[[int], TextLike] = _default_form_text_minimum
    form_text_maximum: Callable[[int], TextLike] = _default_form_text_maximum
    form_number_minimum: Callable[[int | float], TextLike] = _default_form_number_minimum
    form_number_maximum: Callable[[int | float], TextLike] = _default_form_number_maximum
    form_number_finite: TextLike = "Enter a finite number."
    form_duration_minimum: Callable[[int | float], TextLike] = _default_form_duration_minimum
    form_duration_maximum: Callable[[int | float], TextLike] = _default_form_duration_maximum
    form_upload_minimum: Callable[[int], TextLike] = _default_form_upload_minimum
    form_upload_maximum: Callable[[int], TextLike] = _default_form_upload_maximum
    form_date_minimum: Callable[[str], TextLike] = _default_form_date_minimum
    form_date_maximum: Callable[[str], TextLike] = _default_form_date_maximum
    form_time_minimum: Callable[[str], TextLike] = _default_form_time_minimum
    form_time_maximum: Callable[[str], TextLike] = _default_form_time_maximum
    form_datetime_minimum: Callable[[str], TextLike] = _default_form_datetime_minimum
    form_datetime_maximum: Callable[[str], TextLike] = _default_form_datetime_maximum
    form_scale_range: Callable[[int | float, int | float], TextLike] = _default_form_scale_range
    form_invalid_choice: TextLike = "Choose one of the available options."
    form_invalid_choices: TextLike = "Choose only from the available options."
    form_integer_format: TextLike = "Enter a whole number."
    form_number_format: TextLike = "Enter a number."
    form_color_format: TextLike = "Enter a color such as #3498DB."
    form_duration_format: TextLike = "Enter a duration such as 30m, 12h, or 7d."
    form_date_format: TextLike = "Enter a date as YYYY-MM-DD."
    form_time_format: TextLike = "Enter a time as HH:MM."
    form_datetime_format: TextLike = "Enter a date and time as YYYY-MM-DD HH:MM."
    form_time_ambiguous: TextLike = (
        "This local time occurs twice in the selected timezone. Enter a date and time with an explicit UTC offset."
    )
    form_time_nonexistent: TextLike = "This local time does not exist in the selected timezone."
    form_timezone_offset_mismatch: TextLike = "The UTC offset does not match this local time in the selected timezone."
    form_scale_integer: Callable[[int | float, int | float], TextLike] = _default_form_scale_integer
    control_unavailable: TextLike = "This control is no longer available."
    page_jump_unavailable: TextLike = "This pager is no longer available."
    items_per_page: TextLike = "Items per page"
    page_jump_number: TextLike = "Page number"
    page_jump_range: Callable[[int], TextLike] = _default_page_jump_range
    tally_option: Callable[[TextLike, int], TextLike] = _default_tally_option
    tally_voters: Callable[[int], TextLike] = _default_tally_voters

    agreement_participant: Callable[[str, TextLike], TextLike] = _default_agreement_participant
    collection_too_few: Callable[[int], TextLike] = _default_collection_too_few
    collection_too_many: Callable[[int], TextLike] = _default_collection_too_many
    collection_duplicate: TextLike = "This entry has already been added."
    collection_incomplete: TextLike = "Fill in more details to add this entry."
    multi_choice_select_options: TextLike = "Select options"
    multi_choice_too_few: Callable[[int], TextLike] = _default_multi_choice_too_few
    multi_choice_too_many: Callable[[int], TextLike] = _default_multi_choice_too_many
    multi_choice_unavailable: TextLike = "One or more selected options are no longer available."
    multi_choice_remove_unavailable: TextLike = "Remove unavailable options"
    multi_choice_exclusive: Callable[[TextLike], TextLike] = _default_multi_choice_exclusive
    multi_choice_selected: Callable[[int], TextLike] = _default_multi_choice_selected
    multi_choice_limit: TextLike = "Remove a selection to choose another option."
    multi_choice_empty: TextLike = "No available options."
    multi_choice_options: TextLike = "Options"

    dev_name: TextLike = "dev"
    dev_ui_name: TextLike = "ui"
    dev_help: TextLike = "Development-only operational diagnostics."
    dev_ui_help: TextLike = "Open the unified operational dashboard."
    dev_inspect_name: TextLike = "Inspect UI"


default = Chrome()
current = ContextKey[Chrome]("chrome")
localization = ContextKey[Localization]("localization")


__all__ = [
    "Chrome",
    "current",
    "default",
    "localization",
]
