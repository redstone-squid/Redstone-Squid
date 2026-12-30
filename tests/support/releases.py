"""Release claims for test builds."""

from squid.core.builds.domain.release_claims import EDITIONS, BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.errors import JSONValue
from squid.core.versions.domain import MinecraftVersion


def declared(*names: str) -> dict[str, JSONValue]:
    """A stored declaration of releases such as "Java 1.21.0", each the newest when declared."""
    releases = [MinecraftVersion.parse(name) for name in names]
    claims = {
        edition: EditionClaims(
            edition,
            tuple(
                ReleaseClaim("exact", release.number, onward=True) for release in releases if release.edition == edition
            ),
        )
        for edition in EDITIONS
        if any(release.edition == edition for release in releases)
    }
    return BuildCompatibility(tuple(claims.values())).to_json()
