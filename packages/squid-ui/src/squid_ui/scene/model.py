"""Portable scene envelopes, the values they carry, and the contracts target scenes build on."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, ClassVar, Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from squid_ui.content.assets import Asset as ContentAsset
from squid_ui.errors import DrawInvariantError, LayoutInvariantError

type JsonValue = str | int | float | bool | Sequence[JsonValue] | Mapping[str, JsonValue] | None


class ActionMode(StrEnum):
    """The dispatch policy requested by an interactive control.

    Mounted frontends track a render generation so a press can be recognized as coming
    from an older display. EXCLUSIVE serializes actions and rejects stale presses;
    REBASE serializes them but resolves the current binding before invoking it.
    IMMEDIATE skips that lock and generation check. PARALLEL_READ also skips them,
    but runs the handler in a read-only state transaction.
    """

    EXCLUSIVE = "exclusive"
    REBASE = "rebase"
    PARALLEL_READ = "parallel_read"
    IMMEDIATE = "immediate"


class QueryIndexOwner:
    """Keep a render's lazily built query index out of dataclass fields, equality, and serialization.

    Frozen slotted dataclasses inherit this slot without initializing it. Their generated
    copy/pickle state includes only declared fields, so copies start without an index.
    """

    __slots__ = ("_query_index",)
    _query_index: object


class SceneNode:
    """A resolved display value with edges and route metadata declared by its target."""

    __slots__ = ()
    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ()


@runtime_checkable
class RoutedSceneNode(Protocol):
    """A scene value carrying one durable route identifier."""

    @property
    def route_id(self) -> str: ...


class Body(SceneNode):
    """An open, target-owned scene body with a registered wire kind."""

    __slots__ = ()
    KIND: ClassVar[str]


class SceneValue(BaseModel, SceneNode):
    """An immutable, validated scene value."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    @field_validator("instant", check_fields=False)
    @classmethod
    def _aware_instant(cls, value: str) -> str:
        # Keep the instant's source text for renderers while checking the wire format.
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as error:
            message = "instant must be an ISO-8601 date-time"
            raise ValueError(message) from error
        if parsed.utcoffset() is None:
            message = "instant must include a UTC offset"
            raise ValueError(message)
        return value


AssetText = Annotated[str, Field(min_length=1)]


class Asset(SceneValue):
    """An asset declaration keyed to a separately supplied delivery resource."""

    key: AssetText
    name: AssetText
    media_type: AssetText

    @classmethod
    def from_source(cls, source: ContentAsset) -> Self:
        """Copy the file's metadata without carrying its bytes or delivery reference."""
        return cls(key=source.key, name=source.name, media_type=source.media_type)

    @staticmethod
    def index_by_key(assets: Iterable[Asset]) -> dict[str, Asset]:
        """Index declarations for drawing, rejecting ambiguous asset keys."""
        by_key: dict[str, Asset] = {}
        for asset in assets:
            if by_key.setdefault(asset.key, asset) != asset:
                message = f"conflicting scene assets for key {asset.key!r}"
                raise DrawInvariantError(message)
        return by_key


class Pager(SceneValue):
    """A paginator's zero-based selected page, total page count, and content identity."""

    key: str
    page: int = Field(ge=0, strict=True)
    pages: int | None = Field(ge=1, strict=True)
    content_fingerprint: str

    def browser_state(self) -> dict[str, Any]:
        """Return the page coordinates exposed to preview and HTML hosts."""
        # Content identity stays server-side; browser controls only need coordinates.
        return self.model_dump(mode="json", include={"key", "page", "pages"})


@dataclass(frozen=True, slots=True)
class Scene[BodyT = Body](QueryIndexOwner, SceneNode):
    """One planned display, including its target, content, assets, and selected pages.

    The body holds the target's content structure: for example, classic Discord
    messages have content, embeds, and action rows. Callbacks and native frontend
    objects belong to PlanResult and do not cross the scene codec.

    Frozen dataclasses prevent attribute reassignment but do not freeze mappings
    nested in extension payloads. Preserve those values after planning so a scene's
    fingerprint continues to identify the same content.
    """

    DISPLAY_FIELDS: ClassVar[tuple[str, ...]] = ("body",)

    protocol: int
    target: str
    target_version: int
    body: BodyT
    assets: tuple[Asset, ...] = ()
    pagers: tuple[Pager, ...] = ()

    def expect_body[ExpectedT](self, body_type: type[ExpectedT]) -> ExpectedT:
        """Return the body as the requested type, or raise `LayoutInvariantError`."""
        if not isinstance(self.body, body_type):
            message = (
                f"scene for target {self.target!r} has a {type(self.body).__name__} body, not {body_type.__name__}"
            )
            raise LayoutInvariantError(message)
        return self.body
