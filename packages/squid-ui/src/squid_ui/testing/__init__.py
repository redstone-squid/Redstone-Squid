"""Tree queries, frontend doubles, and deterministic helpers for UI tests.

These helpers inspect semantic values and call handlers directly. They do not emulate
mounted dispatch, guards, transactions, or transport. Import them from squid_ui.testing;
they are not promoted into the package root.
"""

from squid_ui.testing._import_isolation import assert_imports_without
from squid_ui.testing.controls import choose, control, press, submit
from squid_ui.testing.events import (
    RecordingResponder,
    UntouchedResponder,
    choice_event,
    page_event,
    press_event,
    selection_event,
    submit_event,
)
from squid_ui.testing.fixtures import ManualClock, text_component
from squid_ui.testing.tree import find, find_all, keys, labels, render_index, render_tree, texts, walk

__all__ = [
    "ManualClock",
    "RecordingResponder",
    "UntouchedResponder",
    "assert_imports_without",
    "choice_event",
    "choose",
    "control",
    "find",
    "find_all",
    "keys",
    "labels",
    "page_event",
    "press",
    "press_event",
    "render_index",
    "render_tree",
    "selection_event",
    "submit",
    "submit_event",
    "text_component",
    "texts",
    "walk",
]
