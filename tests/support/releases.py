"""Release claims for test builds."""

from squid.core.builds.domain.release_claims import EDITIONS, BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.errors import JSONValue
from squid.core.versions.domain import MinecraftVersion


def declared(*names: str) -> dict[str, JSONValue]:
    """A stored declaration of releases such as "Java 1.21.0", each the newest when declared."""
    releases = [MinecraftVersion.parse(name) for name in names]
    claims = {
        edition: tuple(
            ReleaseClaim("exact", release.number, onward=True) for release in releases if release.edition == edition
        )
        for edition in EDITIONS
    }
    return BuildCompatibility(
        tuple(EditionClaims(edition, selected) for edition, selected in claims.items() if selected)
    ).to_json()
