"""Frontend-neutral component runtime and presentation state."""

from squid_ui.context_keys import ContextKey
from squid_ui.presentation_state import (
    ActivePagers,
    CursorState,
    CursorUpdate,
    PresentationState,
    SessionUpdate,
)
from squid_ui.runtime.continuations import ActionDiscardedError, Discarded, PostCommitOperation
from squid_ui.runtime.definition import Component, StatelessComponent
from squid_ui.runtime.histories import (
    History,
    HistoryEntry,
    HistoryEntrySnapshot,
    HistoryEntryState,
    HistoryError,
    HistoryField,
    HistoryRecorder,
    HistoryRequest,
    HistoryResult,
    HistoryResultStatus,
    HistorySnapshot,
    Reversal,
    ReversibleOperation,
    history,
    inspect_histories,
)
from squid_ui.runtime.owner import ComponentRuntime, Invalidation, RenderCandidate
from squid_ui.runtime.services import ManagedService, ServiceOwner, ServiceRun, ServiceRunStatus, UIExecutionHost

__all__ = [
    "ActionDiscardedError",
    "ActivePagers",
    "Component",
    "ComponentRuntime",
    "ContextKey",
    "CursorState",
    "CursorUpdate",
    "Discarded",
    "History",
    "HistoryEntry",
    "HistoryEntrySnapshot",
    "HistoryEntryState",
    "HistoryError",
    "HistoryField",
    "HistoryRecorder",
    "HistoryRequest",
    "HistoryResult",
    "HistoryResultStatus",
    "HistorySnapshot",
    "Invalidation",
    "ManagedService",
    "PostCommitOperation",
    "PresentationState",
    "RenderCandidate",
    "Reversal",
    "ReversibleOperation",
    "ServiceOwner",
    "ServiceRun",
    "ServiceRunStatus",
    "SessionUpdate",
    "StatelessComponent",
    "UIExecutionHost",
    "history",
    "inspect_histories",
]
