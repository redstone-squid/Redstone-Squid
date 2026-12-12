"""Prepare, publish and unwind a transaction's external participants in enlistment order."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, cast

from squid_reactivity._access import _checkpoint
from squid_reactivity.diagnostics import emit_continuation_failure
from squid_reactivity.transactions._context import ExceptionReport, TransactionContext
from squid_reactivity.transactions._patches import CellTarget, SlotValue
from squid_reactivity.transactions._results import TransactionCommit, TransactionContribution

_log = logging.getLogger(__name__)


class TransactionView(Protocol):
    """Read-only access to the frozen overlay during participant preparation."""

    __slots__ = ()

    @property
    def context(self) -> TransactionContext: ...

    def read_staged(self, target: CellTarget) -> SlotValue: ...

    def read_committed(self, target: CellTarget) -> SlotValue: ...


class TransactionParticipant[PreparedT](Protocol):
    """Join a transaction with writes managed outside the state cells.

    Register through enlist. During commit, prepare validates the staged changes
    and returns the data apply needs. Preparation must not publish changes. If it
    fails, the transaction aborts before publication.

    Apply runs synchronously after the commit point and must not fail. Finalize
    runs after all participants have applied, when subscribers can read the full
    result. A finalize failure is reported without undoing the commit.
    """

    __slots__ = ()

    def prepare(self, view: TransactionView) -> PreparedT:
        """Validate pending work and return the data apply() needs.

        Raise to stop the transaction before publication. The engine aborts participants,
        discards staged cell writes, and propagates the error to the transaction caller.
        """
        ...

    def describe_change(self, prepared: PreparedT) -> TransactionContribution | None:
        """Return the participant's reversible token, or no history contribution."""

    def apply(self, prepared: PreparedT) -> None:
        """Publish the prepared change synchronously. This method must not raise."""

    def finalize(self, prepared: PreparedT) -> None:
        """Notify subscribers after all participants have applied.

        An exception here is reported but does not roll back the committed transaction.
        """

    def abort(self, prepared: PreparedT | None, cause: BaseException) -> None:
        """Discard staged work after failure. Called once in reverse participant order."""


@dataclass(slots=True)
class _Entry:
    participant: TransactionParticipant[Any]
    prepared: Any = None


class _Participants:
    """Keep each registration with its preparation result, including on partial failure."""

    def __init__(self) -> None:
        self._entries: dict[object, _Entry] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, key: object) -> TransactionParticipant[Any] | None:
        entry = self._entries.get(key)
        return None if entry is None else entry.participant

    def enlist[ParticipantT: TransactionParticipant[Any]](
        self, key: object, factory: Callable[[], ParticipantT]
    ) -> ParticipantT:
        existing = self.get(key)
        if existing is not None:
            return cast(ParticipantT, existing)
        participant = factory()
        self._entries[key] = _Entry(participant)
        return participant

    def prepare(self, view: TransactionView) -> tuple[TransactionContribution, ...]:
        for entry in self._entries.values():
            _checkpoint("commit.before_participant_prepare")
            entry.prepared = entry.participant.prepare(view)
            _checkpoint("commit.after_participant_prepare")
        return tuple(
            change
            for entry in self._entries.values()
            if (change := entry.participant.describe_change(entry.prepared)) is not None
        )

    def apply(self) -> None:
        try:
            for entry in self._entries.values():
                entry.participant.apply(entry.prepared)
                _checkpoint("commit.after_participant_apply")
        except BaseException:
            _log.critical("an infallible transaction participant apply failed", exc_info=True)
            raise

    def finalize(self, commit: TransactionCommit) -> None:
        for entry in self._entries.values():
            _checkpoint("continuation.before_participant_finalize")
            try:
                entry.participant.finalize(entry.prepared)
            except Exception as error:
                _log.exception("a transaction participant failed to finalize")
                emit_continuation_failure(
                    commit,
                    "participant_finalize",
                    f"{type(entry.participant).__qualname__}.finalize",
                    error,
                )

    def abort(self, cause: BaseException) -> list[ExceptionReport]:
        errors: list[ExceptionReport] = []
        for entry in reversed(self._entries.values()):
            try:
                entry.participant.abort(entry.prepared, cause)
            except Exception as error:
                errors.append(ExceptionReport.capture(error))
                _log.exception("a transaction participant failed to abort")
        return errors
