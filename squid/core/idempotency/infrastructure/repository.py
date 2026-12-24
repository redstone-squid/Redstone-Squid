"""PostgreSQL idempotency repository."""

from collections.abc import Callable
from typing import Any, cast, override
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.idempotency.application import IdempotencyRepository
from squid.core.idempotency.domain import (
    ExistingRequest,
    IdempotencyState,
    PendingRequest,
    Reservation,
    StoredResponse,
    UnsafeHttpMethod,
)
from squid.core.idempotency.infrastructure.crypto import (
    EncryptedResponseBody,
    IdempotencyCiphertextError,
    IdempotencyEncryptionUnavailableError,
    IdempotencyResponseCipher,
    ResponseEncryptionMetadata,
)
from squid.core.idempotency.models import IdempotencyRequest


class PostgresIdempotencyRepository(IdempotencyRepository):
    """Reserve keys across API processes within the caller's transaction.

    The unique caller/key pair decides which process owns a new reservation.
    The caller must commit before executing the operation. A cipher is required
    for storing or replaying responses, but not for a fresh reservation.
    """

    def __init__(
        self,
        active_session: Callable[[], AsyncSession],
        cipher: IdempotencyResponseCipher | None = None,
    ) -> None:
        self._active_session = active_session
        self._cipher = cipher

    @override
    async def reserve(
        self,
        *,
        caller: str,
        key: str,
        fingerprint: bytes,
        method: UnsafeHttpMethod,
        route: str,
        expires_at: Instant,
        now: Instant,
    ) -> Reservation:
        """Insert a reservation or read the existing one, releasing this key first if it has expired.

        Other callers' expired records wait for `purge_expired`, so requests never contend for them.
        """
        candidate_id = uuid4()
        session = self._active_session()
        await session.execute(
            delete(IdempotencyRequest).where(
                IdempotencyRequest.caller == caller,
                IdempotencyRequest.idempotency_key == key,
                IdempotencyRequest.expires_at <= now,
            )
        )
        while True:
            request_id = await session.scalar(
                insert(IdempotencyRequest)
                .values(
                    id=candidate_id,
                    caller=caller,
                    idempotency_key=key,
                    request_fingerprint=fingerprint,
                    method=method,
                    route=route,
                    expires_at=expires_at,
                )
                .on_conflict_do_nothing(index_elements=[IdempotencyRequest.caller, IdempotencyRequest.idempotency_key])
                .returning(IdempotencyRequest.id)
            )
            if request_id is not None:
                return PendingRequest(request_id)
            existing = await session.scalar(
                select(IdempotencyRequest).where(
                    IdempotencyRequest.caller == caller,
                    IdempotencyRequest.idempotency_key == key,
                )
            )
            if existing is not None:
                break
            # The purge deleted the expired record after the insert found it, so the key is free.
        response = self._stored_response(existing) if existing.state is IdempotencyState.COMPLETED else None
        return ExistingRequest(existing.request_fingerprint, response, PendingRequest(existing.id))

    @override
    async def complete(self, request: PendingRequest, response: StoredResponse, *, now: Instant) -> StoredResponse:
        """Store an encrypted response for a reservation that is still pending.

        Concurrent completion returns the first stored response without replacing
        it. Missing reservations raise RuntimeError. Repeated header names keep
        their last value.
        """
        headers = dict(response.headers)
        session = self._active_session()
        existing = await session.scalar(
            select(IdempotencyRequest).where(IdempotencyRequest.id == request.request_id).with_for_update()
        )
        if existing is None:
            msg = f"Idempotency request {request.request_id} was not pending."
            raise RuntimeError(msg)
        if existing.state is IdempotencyState.COMPLETED:
            return self._stored_response(existing)
        encrypted = self._cipher_or_raise().encrypt(
            response.body,
            self._metadata(existing, response.status_code, headers),
        )
        existing.state = IdempotencyState.COMPLETED
        existing.response_status = response.status_code
        existing.response_headers = headers
        existing.response_body_ciphertext = encrypted.ciphertext
        existing.response_body_key_id = encrypted.key_id
        existing.response_body_nonce = encrypted.nonce
        existing.completed_at = now
        return response

    @override
    async def purge_expired(self, *, now: Instant) -> int:
        """Delete expired reservations independently of incoming API traffic."""
        session = self._active_session()
        result = cast(
            CursorResult[Any],
            await session.execute(delete(IdempotencyRequest).where(IdempotencyRequest.expires_at <= now)),
        )
        return result.rowcount

    def _stored_response(self, request: IdempotencyRequest) -> StoredResponse:
        if (
            request.response_status is None
            or request.response_headers is None
            or request.response_body_ciphertext is None
            or request.response_body_key_id is None
            or request.response_body_nonce is None
        ):
            msg = "A completed idempotency response lacks authenticated ciphertext fields."
            raise IdempotencyCiphertextError(msg)
        headers = request.response_headers
        body = self._cipher_or_raise().decrypt(
            EncryptedResponseBody(
                key_id=request.response_body_key_id,
                nonce=request.response_body_nonce,
                ciphertext=request.response_body_ciphertext,
            ),
            self._metadata(request, request.response_status, headers),
        )
        return StoredResponse(
            status_code=request.response_status,
            headers=tuple(headers.items()),
            body=body,
        )

    def _cipher_or_raise(self) -> IdempotencyResponseCipher:
        if self._cipher is None:
            msg = "The idempotency repository was used for response storage without an encryption keyring."
            raise IdempotencyEncryptionUnavailableError(msg)
        return self._cipher

    @staticmethod
    def _metadata(
        request: IdempotencyRequest,
        status_code: int,
        headers: dict[str, str],
    ) -> ResponseEncryptionMetadata:
        return ResponseEncryptionMetadata(
            request_id=request.id,
            caller=request.caller,
            idempotency_key=request.idempotency_key,
            request_fingerprint=request.request_fingerprint,
            method=request.method,
            route=request.route,
            status_code=status_code,
            headers=headers,
        )
