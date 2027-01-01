"""Application-owned translations for framework controls and validation."""

from math import ceil

import squid_ui as ui
from squid_i18n import NUMBER, md_tr, tr


def _try_again_in(seconds: float) -> ui.text.Text:
    """Round a guard's remaining cooldown up to whole seconds before wording it."""
    whole = max(1, ceil(seconds))
    return tr(
        t"""
        bot-ui-try-again-in-seconds = {{ {NUMBER(whole)} ->
            [one] Try again in {NUMBER(whole)} second.
           *[other] Try again in {NUMBER(whole)} seconds.
        }}
        """
    )


def _chrome_step_progress(step: int, steps: int) -> ui.TextLike:
    return md_tr(t"ui-chrome-step-progress = Step {step} of {steps}")


def _chrome_range_footer(first: int, last: int) -> ui.TextLike:
    return md_tr(t"ui-chrome-range-footer = {first}\N{EN DASH}{last}")


def _chrome_approximate_total_footer(first: int, last: int, total: int) -> ui.TextLike:
    return md_tr(t"ui-chrome-approximate-total-footer = {first}\N{EN DASH}{last} of ~{total}")


def _chrome_total_range_footer(first: int, last: int, total: int) -> ui.TextLike:
    return md_tr(t"ui-chrome-total-range-footer = {first}\N{EN DASH}{last} of {total}")


def _chrome_page_option(page: int) -> ui.TextLike:
    return md_tr(t"ui-chrome-page-option = Page {page}")


def _chrome_slot_count(count: int, capacity: int | None) -> ui.TextLike:
    return (
        md_tr(t"ui-chrome-slot-count = {count}")
        if capacity is None
        else md_tr(t"ui-chrome-slot-capacity = {count}/{capacity}")
    )


def _chrome_approved_count(count: int, total: int) -> ui.TextLike:
    return md_tr(t"ui-chrome-approved-count = Approved: {count}/{total}")


def _form_text_minimum(minimum: int) -> ui.TextLike:
    return tr(
        t"""
        ui-form-text-minimum = {{ {NUMBER(minimum)} ->
            [one] Enter at least {NUMBER(minimum)} character.
           *[other] Enter at least {NUMBER(minimum)} characters.
        }}
        """
    )


def _form_text_maximum(maximum: int) -> ui.TextLike:
    return tr(
        t"""
        ui-form-text-maximum = {{ {NUMBER(maximum)} ->
            [one] Enter no more than {NUMBER(maximum)} character.
           *[other] Enter no more than {NUMBER(maximum)} characters.
        }}
        """
    )


def _form_number_minimum(minimum: int | float) -> ui.TextLike:
    return md_tr(t"ui-form-number-minimum = Enter a value of at least {minimum}.")


def _form_number_maximum(maximum: int | float) -> ui.TextLike:
    return md_tr(t"ui-form-number-maximum = Enter a value no greater than {maximum}.")


def _form_duration_minimum(minimum: int | float) -> ui.TextLike:
    return tr(
        t"""
        ui-form-duration-minimum = {{ {NUMBER(minimum)} ->
            [one] Enter a duration of at least {NUMBER(minimum)} second.
           *[other] Enter a duration of at least {NUMBER(minimum)} seconds.
        }}
        """
    )


def _form_duration_maximum(maximum: int | float) -> ui.TextLike:
    return tr(
        t"""
        ui-form-duration-maximum = {{ {NUMBER(maximum)} ->
            [one] Enter a duration no longer than {NUMBER(maximum)} second.
           *[other] Enter a duration no longer than {NUMBER(maximum)} seconds.
        }}
        """
    )


def _form_upload_minimum(minimum: int) -> ui.TextLike:
    return tr(
        t"""
        ui-form-upload-minimum = {{ {NUMBER(minimum)} ->
            [one] Upload at least {NUMBER(minimum)} file.
           *[other] Upload at least {NUMBER(minimum)} files.
        }}
        """
    )


def _form_upload_maximum(maximum: int) -> ui.TextLike:
    return tr(
        t"""
        ui-form-upload-maximum = {{ {NUMBER(maximum)} ->
            [one] Upload no more than {NUMBER(maximum)} file.
           *[other] Upload no more than {NUMBER(maximum)} files.
        }}
        """
    )


def _form_date_minimum(value: str) -> ui.TextLike:
    return md_tr(t"ui-form-date-minimum = Enter a date on or after {value}.")


def _form_date_maximum(value: str) -> ui.TextLike:
    return md_tr(t"ui-form-date-maximum = Enter a date on or before {value}.")


def _form_time_minimum(value: str) -> ui.TextLike:
    return md_tr(t"ui-form-time-minimum = Enter a time at or after {value}.")


def _form_time_maximum(value: str) -> ui.TextLike:
    return md_tr(t"ui-form-time-maximum = Enter a time at or before {value}.")


def _form_datetime_minimum(value: str) -> ui.TextLike:
    return md_tr(t"ui-form-datetime-minimum = Enter a date and time on or after {value}.")


def _form_datetime_maximum(value: str) -> ui.TextLike:
    return md_tr(t"ui-form-datetime-maximum = Enter a date and time on or before {value}.")


def _form_scale_range(minimum: int | float, maximum: int | float) -> ui.TextLike:
    return md_tr(t"ui-form-scale-range = Choose a value from {minimum} to {maximum}.")


def _form_scale_integer(minimum: int | float, maximum: int | float) -> ui.TextLike:
    return md_tr(t"ui-form-scale-integer = Choose a whole number from {minimum} to {maximum}.")


def _page_jump_range(pages: int) -> ui.TextLike:
    return md_tr(t"ui-page-jump-range = Enter a page from 1 to {pages}.")


def _tally_option(label: ui.TextLike, count: int) -> ui.TextLike:
    return md_tr(t"ui-tally-option = {label} — {NUMBER(count)}")


def _tally_voters(count: int) -> ui.TextLike:
    return tr(
        t"""
        ui-tally-voters = {{ {NUMBER(count)} ->
            [one] {NUMBER(count)} voter
           *[other] {NUMBER(count)} voters
        }}
        """
    )


def _agreement_participant(mark: str, display: ui.TextLike) -> ui.TextLike:
    return tr(t"widgets-agreement-participant = {mark} {display}")


def _collection_too_few(minimum: int) -> ui.TextLike:
    return tr(
        t"""
        widgets-collection-too-few = {{ {NUMBER(minimum)} ->
            [one] Add at least {NUMBER(minimum)} entry.
           *[other] Add at least {NUMBER(minimum)} entries.
        }}
        """
    )


def _collection_too_many(maximum: int) -> ui.TextLike:
    return tr(
        t"""
        widgets-collection-too-many = {{ {NUMBER(maximum)} ->
            [one] Keep no more than {NUMBER(maximum)} entry.
           *[other] Keep no more than {NUMBER(maximum)} entries.
        }}
        """
    )


def _multi_choice_selected(count: int) -> ui.TextLike:
    return tr(t"widgets-multi-choice-selected = {NUMBER(count)} selected")


def _multi_choice_too_few(minimum: int) -> ui.TextLike:
    return tr(
        t"""
        widgets-multi-choice-too-few = {{ {NUMBER(minimum)} ->
            [one] Select at least {NUMBER(minimum)} option.
           *[other] Select at least {NUMBER(minimum)} options.
        }}
        """
    )


def _multi_choice_too_many(maximum: int) -> ui.TextLike:
    return tr(
        t"""
        widgets-multi-choice-too-many = {{ {NUMBER(maximum)} ->
            [one] Select no more than {NUMBER(maximum)} option.
           *[other] Select no more than {NUMBER(maximum)} options.
        }}
        """
    )


def _multi_choice_exclusive(group_label: ui.TextLike) -> ui.TextLike:
    return tr(t"widgets-multi-choice-exclusive = {group_label} cannot be combined with an exclusive group.")


CHROME = ui.chrome.Chrome(
    dev_name=tr(t"command-dev-name = dev"),
    dev_ui_name=tr(t"command-dev-ui-name = ui"),
    dev_help=tr(t"command-dev-help = Development-only operational diagnostics."),
    dev_ui_help=tr(t"command-dev-ui-help = Open the unified operational dashboard."),
    dev_inspect_name=tr(t"command-dev-inspect-name = Inspect UI"),
    agreement_participant=_agreement_participant,
    collection_too_few=_collection_too_few,
    collection_too_many=_collection_too_many,
    collection_duplicate=tr(t"widgets-collection-duplicate = This entry has already been added."),
    collection_incomplete=tr(t"widgets-collection-incomplete = Fill in more details to add this entry."),
    multi_choice_select_options=tr(t"widgets-multi-choice-select-options = Select options"),
    multi_choice_too_few=_multi_choice_too_few,
    multi_choice_too_many=_multi_choice_too_many,
    multi_choice_unavailable=tr(
        t"widgets-multi-choice-unavailable = One or more selected options are no longer available."
    ),
    multi_choice_remove_unavailable=tr(t"widgets-multi-choice-remove-unavailable = Remove unavailable options"),
    multi_choice_exclusive=_multi_choice_exclusive,
    multi_choice_selected=_multi_choice_selected,
    multi_choice_limit=tr(t"widgets-multi-choice-limit = Remove a selection to choose another option."),
    multi_choice_empty=tr(t"widgets-multi-choice-empty = No available options."),
    multi_choice_options=tr(t"widgets-multi-choice-options = Options"),
    form_invalid_boolean=tr(t"ui-form-invalid-boolean = Choose yes or no."),
    form_required=tr(t"ui-form-required = This field is required."),
    form_text_minimum=_form_text_minimum,
    form_text_maximum=_form_text_maximum,
    form_number_minimum=_form_number_minimum,
    form_number_maximum=_form_number_maximum,
    form_number_finite=tr(t"ui-form-number-finite = Enter a finite number."),
    form_duration_minimum=_form_duration_minimum,
    form_duration_maximum=_form_duration_maximum,
    form_upload_minimum=_form_upload_minimum,
    form_upload_maximum=_form_upload_maximum,
    form_date_minimum=_form_date_minimum,
    form_date_maximum=_form_date_maximum,
    form_time_minimum=_form_time_minimum,
    form_time_maximum=_form_time_maximum,
    form_datetime_minimum=_form_datetime_minimum,
    form_datetime_maximum=_form_datetime_maximum,
    form_scale_range=_form_scale_range,
    form_invalid_choice=tr(t"ui-form-invalid-choice = Choose one of the available options."),
    form_invalid_choices=tr(t"ui-form-invalid-choices = Choose only from the available options."),
    form_integer_format=tr(t"ui-form-integer-format = Enter a whole number."),
    form_number_format=tr(t"ui-form-number-format = Enter a number."),
    form_color_format=tr(t"ui-form-color-format = Enter a color such as #3498DB."),
    form_duration_format=tr(t"ui-form-duration-format = Enter a duration such as 30m, 12h, or 7d."),
    form_date_format=tr(t"ui-form-date-format = Enter a date as YYYY-MM-DD."),
    form_time_format=tr(t"ui-form-time-format = Enter a time as HH:MM."),
    form_datetime_format=tr(t"ui-form-datetime-format = Enter a date and time as YYYY-MM-DD HH:MM."),
    form_time_ambiguous=tr(
        t"ui-form-time-ambiguous = This local time occurs twice in the selected timezone. Enter a date and time with an explicit UTC offset."
    ),
    form_time_nonexistent=tr(t"ui-form-time-nonexistent = This local time does not exist in the selected timezone."),
    form_timezone_offset_mismatch=tr(
        t"ui-form-timezone-offset-mismatch = The UTC offset does not match this local time in the selected timezone."
    ),
    form_scale_integer=_form_scale_integer,
    control_unavailable=tr(t"ui-control-unavailable = This control is no longer available."),
    page_jump_unavailable=tr(t"ui-page-jump-unavailable = This pager is no longer available."),
    items_per_page=tr(t"ui-items-per-page = Items per page"),
    page_jump_number=tr(t"ui-page-jump-number = Page number"),
    page_jump_range=_page_jump_range,
    tally_option=_tally_option,
    tally_voters=_tally_voters,
    and_n_more=lambda count: md_tr(t"bot-ui-and-more = …and {count} more."),
    not_yours=tr(t"ui-chrome-not-yours = These controls belong to someone else."),
    session_ended=tr(t"bot-ui-this-session-has-ended = This session has ended."),
    not_now=tr(t"bot-ui-you-can-t-do-that-right-now = You can't do that right now."),
    try_again_in=_try_again_in,
    working=tr(t"bot-ui-working = Working…"),
    updates_paused=tr(
        t"bot-ui-live-updates-paused-press-any-control-to = Live updates paused — press any control to resume."
    ),
    session_expiring=tr(t"bot-ui-this-session-is-about-to-expire = This session is about to expire."),
    continue_session=tr(t"bot-ui-continue-session = Continue Session"),
    screen_closed=tr(t"ui-chrome-screen-closed = This screen has closed."),
    sent_privately=tr(t"bot-ui-sent-by-direct-message = Sent by direct message."),
    dm_unavailable=tr(
        t"bot-ui-this-reply-is-too-private-for-a = This reply is too private for a channel, and your "
        t"direct messages are closed. Run the command in a direct message, or allow direct messages and "
        t"retry."
    ),
    previous=tr(t"bot-ui-previous = Previous"),
    next=tr(t"bot-ui-next = Next"),
    back=tr(t"bot-ui-back = Back"),
    home=tr(t"bot-ui-home = Home"),
    close=tr(t"bot-ui-close = Close"),
    select_conversations=tr(t"bot-ui-select-conversations = Select conversations"),
    select_users=tr(t"bot-ui-select-users = Select people"),
    select_item=tr(t"bot-ui-select-item = Choose an item"),
    selected=tr(t"bot-ui-selected = Selected"),
    unavailable=tr(t"bot-ui-unavailable = Unavailable"),
    on=tr(t"bot-ui-on = On"),
    off=tr(t"bot-ui-off = Off"),
    download=tr(t"bot-ui-download = Download"),
    image=tr(t"bot-ui-image = Image"),
    spoiler=tr(t"bot-ui-spoiler = Spoiler"),
    confirm=tr(t"bot-ui-confirm = Confirm"),
    cancel=tr(t"bot-ui-cancel = Cancel"),
    apply=tr(t"bot-ui-apply = Apply"),
    save=tr(t"bot-ui-save = Save"),
    unsaved=tr(t"bot-ui-unsaved-changes = Unsaved changes"),
    search=tr(t"bot-ui-search = Search"),
    no_results=tr(t"bot-ui-no-results = No results"),
    no_entries=tr(t"ui-chrome-no-entries = No entries"),
    loading=tr(t"ui-chrome-loading = Loading…"),
    load_failed=tr(t"ui-chrome-load-failed = Could not load entries."),
    retry=tr(t"bot-submission-search-view-retry = Retry"),
    entry_removed=tr(t"ui-chrome-entry-removed = Could not find that item."),
    end_of_entries=tr(t"ui-chrome-end-of-entries = No more entries in this direction."),
    decided=lambda label: md_tr(t"bot-ui-you-chose = You chose {label}."),
    add=tr(t"bot-ui-add = Add"),
    edit=tr(t"bot-ui-edit = Edit"),
    remove=tr(t"bot-ui-remove = Remove"),
    move_up=tr(t"bot-ui-move-up = Move up"),
    move_down=tr(t"bot-ui-move-down = Move down"),
    review=tr(t"bot-ui-review = Review"),
    finish=tr(t"bot-ui-finish = Finish"),
    unanswered=tr(t"bot-ui-not-answered-yet = Not answered yet"),
    page_footer=lambda page, pages: md_tr(t"bot-ui-page-of = Page {page} of {pages}"),
    split_page_footer=lambda part, parts: md_tr(
        t"bot-ui-split-page-part = Page too big to fit \N{MIDDLE DOT} part {part} of {parts}"
    ),
    changed_elsewhere=tr(t"ui-chrome-changed-elsewhere = Someone else changed this while you were working. Try again."),
    older=tr(t"ui-chrome-older = Older"),
    newer=tr(t"ui-chrome-newer = Newer"),
    undo=tr(t"ui-chrome-undo = Undo"),
    redo=tr(t"ui-chrome-redo = Redo"),
    continue_step=tr(t"ui-chrome-continue = Continue"),
    step_progress=_chrome_step_progress,
    range_footer=_chrome_range_footer,
    approximate_total_footer=_chrome_approximate_total_footer,
    total_range_footer=_chrome_total_range_footer,
    jump_to_page=tr(t"ui-chrome-jump-to-page = Jump to a page"),
    page_option=_chrome_page_option,
    waitlist=tr(t"ui-chrome-waitlist = Waitlist"),
    full=tr(t"ui-chrome-full = Full"),
    slot_count=_chrome_slot_count,
    approve=tr(t"ui-chrome-approve = Approve"),
    withdraw=tr(t"ui-chrome-withdraw = Withdraw"),
    approved_count=_chrome_approved_count,
)
