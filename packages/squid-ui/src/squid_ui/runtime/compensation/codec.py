"""Versioned JSON encoding for stored compensation records."""

import json
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from squid_reactivity.operations import OperationContext
from squid_reactivity.transactions import CausalRef, ExceptionReport
from squid_ui.runtime.compensation.model import CompensationIntent, CompensationRecord, CompensationStatus


class _CompensationRecordWire(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = Field(default=1, alias="schema")
    execution_id: uuid.UUID
    cause: CausalRef | None
    root_action_id: uuid.UUID | None
    name: str
    original_action_id: uuid.UUID
    idempotency_key: str
    started_at: datetime
    status: CompensationStatus
    attempts: int
    updated_at: datetime
    error: ExceptionReport | None


class CompensationRecordCodec:
    """JSON schema 1 codec for application-owned durable compensation records."""

    # Schema 1 retains its original JSON keys so saved records remain readable.
    schema_version = 1
    max_encoded_bytes = 65_536

    def encode(self, record: CompensationRecord) -> bytes:
        context = record.intent.context
        wire = _CompensationRecordWire(
            execution_id=context.execution_id,
            cause=context.cause,
            root_action_id=context.root_transaction_id,
            name=context.name,
            original_action_id=record.intent.original_transaction_id,
            idempotency_key=record.intent.idempotency_key,
            started_at=record.intent.started_at,
            status=record.status,
            attempts=record.attempts,
            updated_at=record.updated_at,
            error=record.error,
        )
        return json.dumps(wire.model_dump(mode="json", by_alias=True), sort_keys=True, separators=(",", ":")).encode()

    def decode(self, data: bytes) -> CompensationRecord:
        if len(data) > self.max_encoded_bytes:
            message = "compensation record exceeds the maximum encoded size"
            raise ValueError(message)
        try:
            wire = _CompensationRecordWire.model_validate_json(data, strict=True)
        except ValidationError as error:
            try:
                payload = json.loads(data)
            except UnicodeDecodeError, json.JSONDecodeError:
                payload = None
            if isinstance(payload, dict) and payload.get("schema") != self.schema_version:
                message = f"unsupported compensation record schema {payload.get('schema')!r}"
                raise ValueError(message) from error
            message = "compensation record has a corrupt schema"
            raise ValueError(message) from error
        context = OperationContext(
            wire.execution_id,
            wire.cause,
            wire.root_action_id,
            wire.name,
        )
        intent = CompensationIntent(
            context,
            wire.original_action_id,
            wire.idempotency_key,
            wire.started_at,
        )
        return CompensationRecord(
            intent,
            wire.status,
            wire.attempts,
            wire.updated_at,
            wire.error,
        )
