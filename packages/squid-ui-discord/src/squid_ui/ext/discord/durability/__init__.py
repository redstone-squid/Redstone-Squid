"""Restore live UI sessions onto their existing messages after a process restart.

ComponentRegistry names the recipes that rebuild components, callbacks, access policies,
and host dependencies. Snapshots save persistent component fields and presentation state,
such as the current page or selection; they do not serialize running Python objects.

DurableSessionRuntime coordinates the session store with a frontend that can reconnect
messages. DiscordFrontend records public message coordinates and replaces temporary
interaction-token access with bot-token editing. Register restore recipes before starting
recovery; DurableBot provides the login-before-recovery-before-gateway ordering.
"""

from squid_storage import (
    AdmissionToken,
    ClaimToken,
    DurableSessionStore,
    MemorySessionStore,
    PostgresSessionStore,
    PostgresTopicBridge,
    SessionRecord,
    SQLiteSessionStore,
    TopicBridgeSnapshot,
)
from squid_ui.ext.discord.target import DEFAULT_TARGETS, TargetRegistry

from .bot import DurableBot
from .frontend import (
    DiscordFrontend,
    DurableFrontend,
    Missing,
    NotDurable,
    Promoted,
    Reconnected,
    RecoveredBinding,
    Unreachable,
)
from .recovery import RecoveryItem, RecoveryReport
from .runtime import (
    DurabilityHealth,
    DurableOpenResult,
    DurableRuntimeSnapshot,
    DurableSession,
    DurableSessionRuntime,
    PurgeResult,
)
from .session_records import (
    DurableSessionCodec,
    DurableSessionRecord,
    SessionRootRecord,
    encode_session_scope,
)
from .state import (
    ComponentRegistry,
    ComponentState,
    DurableAddress,
    DurableMessageRootCodec,
    DurableMessageRootRecord,
    MessageRootState,
    MessageRootStateCodec,
    MessageRootStateError,
    PresentationSnapshot,
    RestoreContext,
    migrate_component_state,
)

__all__ = [
    "DEFAULT_TARGETS",
    "AdmissionToken",
    "ClaimToken",
    "ComponentRegistry",
    "ComponentState",
    "DiscordFrontend",
    "DurabilityHealth",
    "DurableAddress",
    "DurableBot",
    "DurableFrontend",
    "DurableMessageRootCodec",
    "DurableMessageRootRecord",
    "DurableOpenResult",
    "DurableRuntimeSnapshot",
    "DurableSession",
    "DurableSessionCodec",
    "DurableSessionRecord",
    "DurableSessionRuntime",
    "DurableSessionStore",
    "MemorySessionStore",
    "MessageRootState",
    "MessageRootStateCodec",
    "MessageRootStateError",
    "Missing",
    "NotDurable",
    "PostgresSessionStore",
    "PostgresTopicBridge",
    "PresentationSnapshot",
    "Promoted",
    "PurgeResult",
    "Reconnected",
    "RecoveredBinding",
    "RecoveryItem",
    "RecoveryReport",
    "RestoreContext",
    "SQLiteSessionStore",
    "SessionRecord",
    "SessionRootRecord",
    "TargetRegistry",
    "TopicBridgeSnapshot",
    "Unreachable",
    "encode_session_scope",
    "migrate_component_state",
]
