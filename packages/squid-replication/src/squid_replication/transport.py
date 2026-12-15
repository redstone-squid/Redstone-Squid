"""Transport-neutral envelopes for committed replicated updates."""

import base64
import binascii
import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, ValidationError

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

    def check_size(self, encoded_size: int, payload_size: int, checkpoint_limit: int) -> None:
        limit = MAX_UPDATE_BYTES if self.origin_action is not None else checkpoint_limit
        if payload_size > limit or encoded_size - len(self.payload) > _MAX_ROUTING_BYTES:
            message = "replicated envelope exceeds the maximum encoded size"
            raise ValueError(message)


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

    def encode(self) -> bytes:
        """Encode the envelope without interpreting the backend payload."""
        if self.schema != 1:
            message = "replicated envelope has an unsupported schema"
            raise ValueError(message)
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
        encoded = json.dumps(
            envelope.model_dump(mode="json", by_alias=True), sort_keys=True, separators=(",", ":")
        ).encode()
        envelope.check_size(len(encoded), len(self.payload), MAX_CHECKPOINT_BYTES)
        return encoded

    @classmethod
    def decode(cls, encoded: bytes, *, max_checkpoint_bytes: int = MAX_CHECKPOINT_BYTES) -> ReplicationUpdate:
        """Decode and verify an untrusted envelope before it reaches the commit gate."""
        # Bound JSON parsing before allocating the Base64 payload.
        limit = min(max_checkpoint_bytes, MAX_CHECKPOINT_BYTES)
        if len(encoded) > _MAX_ROUTING_BYTES + 4 * ((limit + 2) // 3):
            message = "replicated envelope exceeds the maximum encoded size"
            raise ValueError(message)
        try:
            envelope = _UpdateEnvelope.model_validate_json(encoded, strict=True)
        except ValidationError as error:
            try:
                body = json.loads(encoded)
            except UnicodeDecodeError, json.JSONDecodeError:
                message = "replicated envelope is not valid JSON"
                raise ValueError(message) from error
            if not isinstance(body, dict) or any(item["loc"] == ("schema",) for item in error.errors()):
                message = "replicated envelope has an unsupported schema"
            elif any(item["loc"] and item["loc"][0] in ("update_id", "origin_action") for item in error.errors()):
                message = "replicated envelope has invalid encoded identifiers or payload"
            else:
                message = "replicated envelope has invalid routing fields"
            raise ValueError(message) from error
        try:
            payload = base64.b64decode(envelope.payload, validate=True)
        except (binascii.Error, ValueError, TypeError) as error:
            message = "replicated envelope has invalid encoded identifiers or payload"
            raise ValueError(message) from error
        envelope.check_size(len(encoded), len(payload), limit)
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
