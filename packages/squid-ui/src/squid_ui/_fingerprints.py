"""Length-prefixed hashes of ordered UI identities."""

from collections.abc import Iterable
from hashlib import blake2s


def digest_parts(parts: Iterable[bytes]) -> bytes:
    digest = blake2s(digest_size=16)
    for part in parts:
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    return digest.digest()


def content_fingerprint(parts: Iterable[str]) -> str:
    """Identify ordered content keys without conflating adjacent path segments."""
    return digest_parts(part.encode() for part in parts).hex()
