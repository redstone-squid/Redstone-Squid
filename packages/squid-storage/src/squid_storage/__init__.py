"""Persist UI sessions and application-scoped values.

DurableSessionStore keeps published sessions and coordinates which host may
update or replace them. ScopedStore holds typed values under a slot name and
scope, such as preferences for one member. PersistentStatePool connects scoped
storage to reactive Reactive, restoring values on load and queuing snapshots
after commits. Memory, SQLite, and PostgreSQL implementations share these
contracts; PostgresTopicBridge carries change notifications between processes.
"""

from squid_storage.backends.memory import MemoryScopedStore, MemorySessionStore
from squid_storage.backends.postgres import PostgresScopedStore, PostgresSessionStore
from squid_storage.backends.sqlite import SQLiteScopedStore, SQLiteSessionStore
from squid_storage.persistent_state import PersistentStatePool
from squid_storage.scoped import JsonSlotCodec, ScopedStore, Slot, SlotCodec, SlotVersionError, StorageError, json_codec
from squid_storage.sessions import AdmissionToken, ClaimToken, DurableSessionStore, SessionRecord
from squid_storage.topics import PostgresTopicBridge, TopicBridgeSnapshot

__all__ = [
    "AdmissionToken",
    "ClaimToken",
    "DurableSessionStore",
    "JsonSlotCodec",
    "MemoryScopedStore",
    "MemorySessionStore",
    "PersistentStatePool",
    "PostgresScopedStore",
    "PostgresSessionStore",
    "PostgresTopicBridge",
    "SQLiteScopedStore",
    "SQLiteSessionStore",
    "ScopedStore",
    "SessionRecord",
    "Slot",
    "SlotCodec",
    "SlotVersionError",
    "StorageError",
    "TopicBridgeSnapshot",
    "json_codec",
]
