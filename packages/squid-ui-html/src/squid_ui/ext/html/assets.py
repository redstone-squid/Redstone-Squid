"""Resolve declared scene assets for HTML documents and Discord previews."""

import base64
import re
from collections.abc import Callable, Iterable

from squid_ui import scene
from squid_ui.content.assets import Asset, StoredAsset, http_url
from squid_ui.planning.result import PlanResult
from squid_ui.planning.target import AssetResolver

_MEDIA_TYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*")


class AssetUrls:
    """Resolve references within one scene using the host's URLs or the plan's file sources."""

    def __init__[BodyT](
        self, assets: Iterable[scene.Asset], plan: PlanResult[BodyT] | None, resolver: AssetResolver | None
    ) -> None:
        self._by_key = scene.Asset.index_by_key(assets)
        self._urls: dict[scene.Asset, str | None] = {}
        self._by_name: dict[str, scene.Asset | None] = {}
        for asset in self._by_key.values():
            self._by_name[asset.name] = None if asset.name in self._by_name else asset
        self._source: Callable[[str], Asset | None] | None = plan.asset if plan is not None else None
        self._resolver = resolver

    def by_key(self, key: str, name: str, media_type: str) -> str | None:
        metadata = self._by_key.get(key)
        if metadata is None or (metadata.name, metadata.media_type) != (name, media_type):
            return None
        return self._url(metadata)

    def by_name(self, name: str) -> str | None:
        """Resolve a filename only when it names a single declared asset."""
        metadata = self._by_name.get(name)
        return self._url(metadata) if metadata is not None else None

    def _url(self, metadata: scene.Asset) -> str | None:
        if metadata not in self._urls:
            self._urls[metadata] = self._resolve(metadata)
        return self._urls[metadata]

    def _resolve(self, metadata: scene.Asset) -> str | None:
        if self._resolver is not None and (resolved := self._resolver(metadata)) is not None:
            return http_url(resolved)
        source = self._source(metadata.key) if self._source is not None else None
        if source is None or (source.name, source.media_type) != (metadata.name, metadata.media_type):
            return None
        if isinstance(source.source, StoredAsset):
            return source.url
        if not _MEDIA_TYPE.fullmatch(source.media_type):
            return None
        encoded = base64.b64encode(source.read()).decode("ascii")
        return f"data:{source.media_type};base64,{encoded}"
