"""Transport-neutral envelopes for committed replicated updates."""

import base64
import binascii
import hashlib
import hmac
import uuid
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

MAX_UPDATE_BYTES = 1_048_576
# Loro checkpoints encode state, history, and native metadata together.
MAX_CHECKPOINT_BYTES = 24 * MAX_UPDATE_BYTES
_MAX_ROUTING_BYTES = 100_000


class _UpdateEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    backend: str
    document: str
    hash: str
    origin_action: uuid.UUID | None
    payload: str
    version: int = Field(alias="schema", strict=True, ge=1, le=1)
    source_replica: str
    update_id: uuid.UUID

    @staticmethod
    def check_size(
        payload_bytes: int,
        routing_bytes: int,
        origin_action: uuid.UUID | None,
        checkpoint_limit: int = MAX_CHECKPOINT_BYTES,
    ) -> None:
        limit = MAX_UPDATE_BYTES if origin_action is not None else checkpoint_limit
        if payload_bytes > limit or routing_bytes > _MAX_ROUTING_BYTES:
            message = "replicated envelope exceeds the maximum encoded size"
            raise ValueError(message)


_ENVELOPE = TypeAdapter(_UpdateEnvelope)


@dataclass(frozen=True, slots=True)
class ReplicationUpdate:
    """Routing metadata and backend bytes for one transport update.

    Encoding includes a SHA-256 payload checksum; decoding checks it and validates the
    envelope schema and identifiers. The checksum detects corruption, not sender
    identity. The host transport supplies authentication and authorization.
    """

    document_id: str
    backend_id: str
    source_replica_id: str
    update_id: uuid.UUID
    payload: bytes
    origin_transaction_id: uuid.UUID | None = None
    schema: int = 1

    @classmethod
    def create(
        cls,
        *,
        document_id: str,
        backend_id: str,
        source_replica_id: str,
        payload: bytes,
        origin_transaction_id: uuid.UUID | None,
    ) -> ReplicationUpdate:
        return cls(document_id, backend_id, source_replica_id, uuid.uuid7(), payload, origin_transaction_id)

    @classmethod
    def validate_route(cls, *, document_id: str, backend_id: str, source_replica_id: str) -> None:
        """Check that the route fits both committed edits and checkpoints."""
        # An action UUID takes more space than the null used in a checkpoint.
        cls(document_id, backend_id, source_replica_id, uuid.NIL, b"", uuid.NIL).encode()

    def encode(self) -> bytes:
        """Encode the envelope without interpreting the backend payload."""
        if type(self.schema) is not int or self.schema != 1:
            message = "replicated envelope has an unsupported schema"
            raise ValueError(message)
        # Reject oversized input before hashing and Base64 allocation. JSON escaping
        # and UTF-8 can take more bytes than this lower bound on the routing fields.
        _UpdateEnvelope.check_size(
            len(self.payload),
            len(self.backend_id) + len(self.document_id) + len(self.source_replica_id),
            self.origin_transaction_id,
        )
        envelope = _UpdateEnvelope(
            schema=1,
            backend=self.backend_id,
            document=self.document_id,
            hash=hashlib.sha256(self.payload).hexdigest(),
            origin_action=self.origin_transaction_id,
            payload=base64.b64encode(self.payload).decode("ascii"),
            source_replica=self.source_replica_id,
            update_id=self.update_id,
        )
        encoded = _ENVELOPE.dump_json(envelope, by_alias=True)
        envelope.check_size(len(self.payload), len(encoded) - len(envelope.payload), envelope.origin_action)
        return encoded

    @classmethod
    def decode(cls, encoded: bytes, *, max_checkpoint_bytes: int = MAX_CHECKPOINT_BYTES) -> ReplicationUpdate:
        """Decode and verify an untrusted envelope before it reaches the commit gate."""
        # Bound JSON parsing before allocating the Base64 payload.
        limit = min(max_checkpoint_bytes, MAX_CHECKPOINT_BYTES)
        # The origin is inside the envelope. A smaller checkpoint budget
        # must still admit a full-sized action at this stage.
        largest = max(MAX_UPDATE_BYTES, limit)
        if len(encoded) > _MAX_ROUTING_BYTES + 4 * ((largest + 2) // 3):
            message = "replicated envelope exceeds the maximum encoded size"
            raise ValueError(message)
        try:
            envelope = _ENVELOPE.validate_json(encoded, strict=True)
        except ValidationError as error:
            errors = error.errors(include_input=False, include_url=False)
            if any(item["type"] == "json_invalid" for item in errors):
                message = "replicated envelope is not valid JSON"
            elif any(item["loc"] in ((), ("schema",)) for item in errors):
                message = "replicated envelope has an unsupported schema"
            elif any(item["loc"][0] in ("update_id", "origin_action") for item in errors):
                message = "replicated envelope has invalid encoded identifiers or payload"
            else:
                message = "replicated envelope has invalid routing fields"
            raise ValueError(message) from error
        # Standard Base64 uses four characters per three bytes, with up to two
        # padding characters. Check the smaller edit budget before decoding.
        size = len(envelope.payload)
        padding = int(envelope.payload.endswith("=")) + int(envelope.payload.endswith("=="))
        expected = 3 * (size // 4) - padding
        envelope.check_size(expected, len(encoded) - size, envelope.origin_action, limit)
        try:
            payload = binascii.a2b_base64(envelope.payload, strict_mode=True)
        except (binascii.Error, ValueError, TypeError) as error:
            message = "replicated envelope has invalid encoded identifiers or payload"
            raise ValueError(message) from error
        if len(payload) != expected:
            message = "replicated envelope has invalid encoded identifiers or payload"
            raise ValueError(message)
        if not envelope.hash.isascii() or not hmac.compare_digest(hashlib.sha256(payload).hexdigest(), envelope.hash):
            message = "replicated envelope payload hash does not match"
            raise ValueError(message)
        return cls(
            envelope.document,
            envelope.backend,
            envelope.source_replica,
            envelope.update_id,
            payload,
            envelope.origin_action,
        )


__all__ = ["ReplicationUpdate"]
