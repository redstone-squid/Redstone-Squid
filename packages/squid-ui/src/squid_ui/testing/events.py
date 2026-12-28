"""Construct portable events and record frontend responses."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from squid_ui.content.text import NEUTRAL, Text, TextLike
from squid_ui.interactions import (
    ActionMode,
    ActionResponder,
    Actor,
    ChoiceEvent,
    PressEvent,
    SelectionEvent,
    SubmitEvent,
    Visibility,
)
from squid_ui.interactions.forms import FormIssue, FormLike, SubmitHandler
from squid_ui.pages import PageEvent
from squid_ui.runtime.continuations import PostCommitOperation


@dataclass
class RecordingResponder:
    """Record handler intents without mounted dispatch or transport.

    Notices use neutral localization. Forms record only their schemas; callbacks and
    other presentation options are not retained. on_success records a callback and
    returns a pending handle, but never commits or starts it.
    """

    acknowledged: int = 0
    notices: list[tuple[str, Visibility]] = field(default_factory=list)
    redirects: list[str] = field(default_factory=list)
    forms: list[FormLike] = field(default_factory=list)
    finished: bool = False
    invalidations: int = 0
    on_success_callbacks: list[Callable[[], Awaitable[Any]]] = field(default_factory=list)

    async def acknowledge(self) -> None:
        self.acknowledged += 1

    async def notice(self, text: TextLike, *, visibility: Visibility = Visibility.PRIVATE) -> None:
        self.notices.append((Text(text).document(NEUTRAL).content, visibility))

    async def redirect(self, url: str) -> None:
        self.redirects.append(url)

    def finish_on_success(self) -> None:
        """Record a closure request; this double does not run a transaction or cleanup."""
        self.finished = True

    def on_success[ValueT](
        self, callback: Callable[[], Awaitable[ValueT]], *, name: str | None = None
    ) -> PostCommitOperation[ValueT]:
        """Record the callback without committing an action or executing the work."""
        self.on_success_callbacks.append(callback)
        return PostCommitOperation(callback, name=name or "recorded operation")

    async def present_form(
        self,
        form: FormLike,
        *,
        key: str = "form",
        on_submit: SubmitHandler | None = None,
        mode: ActionMode | None = None,
        label: TextLike = "",
        record: object | None = None,
    ) -> None:
        self.forms.append(form)

    def invalidate(self) -> None:
        self.invalidations += 1


class UntouchedResponder:
    """Reject every response operation so tests fail immediately on an unexpected frontend call."""

    def _unexpected(self, name: str) -> None:
        message = f"this code was not supposed to reach the responder, but called {name}"
        raise AssertionError(message)

    async def acknowledge(self) -> None:
        self._unexpected("acknowledge")

    async def notice(self, text: TextLike, *, visibility: Visibility = Visibility.PRIVATE) -> None:
        self._unexpected("notice")

    async def redirect(self, url: str) -> None:
        self._unexpected("redirect")

    def finish_on_success(self) -> None:
        self._unexpected("finish_on_success")

    def on_success[ValueT](
        self, callback: Callable[[], Awaitable[ValueT]], *, name: str | None = None
    ) -> PostCommitOperation[ValueT]:
        message = "this code was not supposed to reach the responder, but called on_success"
        raise AssertionError(message)

    async def present_form(
        self,
        form: FormLike,
        *,
        key: str = "form",
        on_submit: SubmitHandler | None = None,
        mode: ActionMode | None = None,
        label: TextLike = "",
        record: object | None = None,
    ) -> None:
        self._unexpected("present_form")

    def invalidate(self) -> None:
        self._unexpected("invalidate")


def _responder(responder: ActionResponder | None) -> ActionResponder:
    return RecordingResponder() if responder is None else responder


def press_event(*, actor: str = "1", responder: ActionResponder | None = None, locale: str | None = None) -> PressEvent:
    """A press, carrying a `RecordingResponder` unless one is supplied."""
    return PressEvent(Actor(actor), _responder(responder), locale, context=None)


def selection_event(
    *values: str, actor: str = "1", responder: ActionResponder | None = None, locale: str | None = None
) -> SelectionEvent:
    """A selection of `values`, carrying a `RecordingResponder` unless one is supplied."""
    return SelectionEvent(Actor(actor), _responder(responder), locale, values=values, context=None)


def choice_event(
    *selected: str,
    actor: str = "1",
    responder: ActionResponder | None = None,
    locale: str | None = None,
    added: Sequence[str] = (),
    removed: Sequence[str] = (),
) -> ChoiceEvent:
    """A picker settling on `selected`, carrying a `RecordingResponder` unless one is supplied.

    Distinct from `selection_event`: `semantic.Choices` hands its owner a `ChoiceEvent`, which
    also reports what the interaction added and removed. SelectionEvent carries only
    submitted values, as supplied by a primitive SelectMenu.
    """
    return ChoiceEvent(
        Actor(actor),
        _responder(responder),
        locale,
        selected=selected,
        added=tuple(added),
        removed=tuple(removed),
        context=None,
    )


def page_event(
    page: int, *, actor: str = "1", responder: ActionResponder | None = None, locale: str | None = None
) -> PageEvent:
    """A request to show the zero-based `page`, carrying a `RecordingResponder` unless one is supplied."""
    return PageEvent(Actor(actor), _responder(responder), locale, page=page, context=None)


def submit_event(
    values: Mapping[str, object] | None = None,
    *,
    actor: str = "1",
    responder: ActionResponder | None = None,
    locale: str | None = None,
    attempted: Mapping[str, object] | None = None,
    changes: Mapping[str, object] | None = None,
    errors: Sequence[FormIssue] = (),
) -> SubmitEvent:
    """A form submission, carrying a `RecordingResponder` unless one is supplied."""
    submitted = dict(values or {})
    return SubmitEvent(
        Actor(actor),
        _responder(responder),
        locale,
        values=submitted,
        changes=submitted if changes is None else changes,
        attempted=dict(attempted) if attempted is not None else submitted,
        errors=tuple(errors),
        context=None,
    )
