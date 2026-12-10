"""Persist UI sessions and application-scoped values.

Memory, SQLite, and PostgreSQL implement two contracts. DurableSessionStore
coordinates which host can update a published session. ScopedStore persists
typed values such as a member's preferences. PersistentStatePool restores
reactive models from a scoped store and queues writes after commits.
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
