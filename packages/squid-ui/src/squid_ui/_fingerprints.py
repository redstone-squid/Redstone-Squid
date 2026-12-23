"""Length-prefixed hashes of ordered UI identities."""

from collections.abc import Iterable
from hashlib import blake2s


def digest_parts(parts: Iterable[bytes]) -> bytes:
    framed: list[bytes] = []
    for part in parts:
        framed += (len(part).to_bytes(8), part)
    return blake2s(b"".join(framed), digest_size=16).digest()


def content_fingerprint(parts: Iterable[str]) -> str:
    """Identify ordered content keys without conflating adjacent path segments."""
    return digest_parts(part.encode() for part in parts).hex()
