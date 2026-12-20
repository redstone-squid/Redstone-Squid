"""Submission form options served from the shared suggestion registry.

Form option_source values name suggestion sources. Enumerable sources supply
both form choices and autocomplete results from the same catalog. Queried sources
cannot supply a complete choice list and are rejected here.
"""

import re
from functools import partial
from typing import override

from anyio import fail_after
from mcstatus import JavaServer

from squid.config import CompatibilityServerPreset
from squid.core.builds.domain.compatibility import CompatibilityChoice
from squid.core.builds.form import ChoiceOption
from squid.core.cache import TtlCache
from squid.core.option_revision import content_revision
from squid.core.submissions.application import FormOptionCatalog, FormOptionSet
from squid.core.suggestions.application import SuggestionService, UnknownSuggestionSourceError
from squid.core.suggestions.domain import SourceKind
from squid.core.versions.domain import MinecraftVersion


class SuggestionFormOptionCatalog(FormOptionCatalog):
    """Project registered enumerable sources into choices any client can draw."""

    def __init__(
        self,
        suggestions: SuggestionService,
        server_releases: TtlCache[str, str | None],
        compatibility_servers: tuple[CompatibilityServerPreset, ...] = (),
    ) -> None:
        self._suggestions = suggestions
        self._compatibility_servers = compatibility_servers
        self._server_releases = server_releases

    @override
    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet:
        """Return a deterministic content revision for one supported option source.

        Raise ValueError for unknown or non-enumerable sources. Forms need a full
        choice list, which a source that only supports queries cannot provide.
        """
        if source in {"build_compatibility_versions", "compatibility_servers"}:
            versions = (await self.options("approved_source_versions", category, locale=locale)).options
            names = {version.value for version in versions}
            servers = []
            for server in self._compatibility_servers:
                version = server.version
                if version is None and server.address is not None:
                    version = await self._server_releases.get(
                        server.address, partial(self._advertised_release, server.address)
                    )
                if version is not None and version in names:
                    servers.append(
                        ChoiceOption(
                            CompatibilityChoice(version, server.key, server.server_only).option_value,
                            f"Works on {server.name} · {version}",
                            edition=MinecraftVersion.parse(version).edition
                            if source == "compatibility_servers"
                            else None,
                        )
                    )
            if source == "compatibility_servers":
                return FormOptionSet(source, category, content_revision(servers), tuple(servers))
            latest: dict[str, ChoiceOption] = {}
            older: list[ChoiceOption] = []
            for version in versions:
                edition = version.value.split(" ", 1)[0]
                if edition not in latest:
                    latest[edition] = ChoiceOption(version.value, f"{version.label} (latest {edition})")
                else:
                    older.append(version)
            choices = (*latest.values(), *servers, *older)
            return FormOptionSet(source, category, content_revision(choices), choices)
        try:
            definition = self._suggestions.registry.resolve(source)
        except UnknownSuggestionSourceError as error:
            msg = f"unknown submission option source: {source}"
            raise ValueError(msg) from error
        if definition.kind is not SourceKind.ENUMERABLE:
            msg = f"unknown submission option source: {source}"
            raise ValueError(msg)

        result = await self._suggestions.enumerate(source, source_context={"category": category}, locale=locale)
        choices = tuple(
            ChoiceOption.for_release(MinecraftVersion.parse(item.value), rank)
            if source == "approved_source_versions"
            else ChoiceOption(
                item.value,
                item.label,
                item.value_type,
                item.edition,
                description=item.description if item.kind == "showcase" else None,
                build_count=item.build_count,
            )
            for rank, item in enumerate(result.items)
        )
        # Reuse the suggestion source's revision so both clients can cache the same choices.
        return FormOptionSet(source, category, result.revision or 1, choices)

    @staticmethod
    async def _advertised_release(address: str) -> str | None:
        # A proxy can advertise a range or a custom label. Only accept an exact release.
        try:
            with fail_after(2):
                server = await JavaServer.async_lookup(address, timeout=2)
                status = await server.async_status(tries=1)
            name = status.version.name.strip()
            if re.fullmatch(r"(?:Java )?(?:Beta )?\d{1,5}\.\d{1,5}(?:\.\d{1,5})?(?:_\d+)?", name) is None:
                return None
            release = MinecraftVersion.parse(name)
        except OSError, EOFError, ValueError:
            return None
        return str(release) if release.edition == "Java" else None
