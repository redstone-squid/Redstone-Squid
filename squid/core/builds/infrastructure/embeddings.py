"""Embedding-provider and PostgreSQL vector-index adapters."""

import logging
from collections.abc import Callable
from typing import Self

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
lazy from openai import AsyncOpenAI, OpenAIError

from squid.config import EMBEDDING_DIMENSION, OPENAI_MAX_RETRIES, OPENAI_REQUEST_TIMEOUT_SECONDS, EmbeddingConfig
from squid.core.builds.models import Build
from squid.core.observability import add_counter, trace_span

logger = logging.getLogger(__name__)


class OpenAIEmbeddingModel:
    """Generate vectors through an OpenAI-compatible embeddings API."""

    def __init__(self, client: AsyncOpenAI | None, model: str, *, owns_client: bool = False) -> None:
        self._client = client
        self._model = model
        self._owns_client = owns_client

    @classmethod
    def from_config(cls, config: EmbeddingConfig) -> Self:
        """Create an embedding adapter from typed process configuration."""
        if not config.api_key:
            logger.warning("No OpenAI API key found; build embeddings are disabled.")
            return cls(None, config.model)
        return cls(
            AsyncOpenAI(
                base_url=str(config.base_url),
                api_key=config.api_key.get_secret_value(),
                # The periodic worker awaits this request. Limit provider waits so
                # it can report failures and resume processing the queue.
                timeout=OPENAI_REQUEST_TIMEOUT_SECONDS,
                max_retries=OPENAI_MAX_RETRIES,
            ),
            config.model,
            owns_client=True,
        )

    async def aclose(self) -> None:
        """Close the internally-owned provider client."""
        if self._client is not None and self._owns_client:
            await self._client.close()

    @property
    def enabled(self) -> bool:
        return self._client is not None

    @property
    def model_name(self) -> str:
        """Return the provider model used to version persisted vectors."""
        return self._model

    async def embed(self, text: str) -> list[float] | None:
        """Return a vector, or None if disabled, the provider fails, or its dimensions differ."""
        if self._client is None:
            return None
        try:
            with trace_span(
                "openai.embedding",
                {"squid.provider.name": "openai-compatible", "squid.provider.operation": "embedding"},
            ):
                response = await self._client.embeddings.create(input=text, model=self._model)
        except OpenAIError:
            add_counter(
                "squid.provider.failures",
                attributes={
                    "squid.provider.name": "openai-compatible",
                    "squid.provider.operation": "embedding",
                },
            )
            logger.debug("Failed to generate embedding.", exc_info=True)
            return None
        embedding = response.data[0].embedding
        if len(embedding) != EMBEDDING_DIMENSION:
            logger.error(
                "Embedding provider returned the wrong vector dimension",
                extra={"squid.embedding.dimension": len(embedding), "squid.embedding.expected": EMBEDDING_DIMENSION},
            )
            return None
        return embedding


class PostgresBuildIndex:
    """Read and update vectors on build rows within the caller's transaction."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def needs_vector(self, build_id: int) -> bool:
        """Whether the build exists without a vector."""
        session = self._active_session()
        return await session.scalar(select(Build.id).where(Build.id == build_id, Build.embedding.is_(None))) is not None

    async def fill_missing(self, build_id: int, revision: int, embedding: list[float]) -> bool:
        """Install a vector only while the same revision still needs one."""
        if len(embedding) != EMBEDDING_DIMENSION:
            msg = f"Build embedding must contain exactly {EMBEDDING_DIMENSION} values."
            raise ValueError(msg)
        session = self._active_session()
        updated = await session.scalar(
            update(Build)
            .where(Build.id == build_id, Build.revision == revision, Build.embedding.is_(None))
            .values(embedding=embedding)
            .returning(Build.id)
        )
        return updated is not None

    async def find_nearest(self, embedding: list[float]) -> int | None:
        """Return the nearest vector by cosine distance, regardless of submission status.

        Return None for a vector of the wrong size or an empty index. Callers must
        apply any visibility rules before exposing the result.
        """
        if len(embedding) != EMBEDDING_DIMENSION:
            return None
        statement = (
            select(Build.id)
            .where(Build.embedding.is_not(None))
            .order_by(Build.embedding.cosine_distance(embedding))
            .limit(1)
        )
        session = self._active_session()
        return await session.scalar(statement)
