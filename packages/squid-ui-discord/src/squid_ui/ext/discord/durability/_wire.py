"""Validated JSON shapes for durable Discord state and session records."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class WireComponent(WireModel):
    path: str
    type_id: str
    state: dict[str, Any]
    shared_with: str | None = None


class WirePosition(WireModel):
    anchor: str | None = None
    offset: int
    direction: Literal["around"] = "around"


class WireCursor(WireModel):
    position: WirePosition
    extent: int
    fingerprint: str


class WirePresentation(WireModel):
    # Old snapshots carried planner strategies that no longer affect recovery.
    model_config = ConfigDict(extra="ignore", strict=True)

    cursors: dict[str, WireCursor]
    # Older snapshots kept selections and disclosures apart; they restore with fresh layout state.
    node_values: dict[str, bool | str | None] = Field(default_factory=dict)


class WireTarget(WireModel):
    triple: str
    version: int
    fingerprint: str
    adapter_capabilities: list[str]


class WireState(WireModel):
    protocol: Literal[1]
    component_key: str
    component_version: int
    components: list[WireComponent]
    presentation: WirePresentation
    target: WireTarget


class WireAddress(WireModel):
    frontend: str
    values: dict[str, str | int]


class WireMount(WireModel):
    protocol: Literal[1]
    state: WireState
    address: WireAddress
    expires_at: float | None = Field(default=None, allow_inf_nan=False)


class WireSessionRoot(WireModel):
    id: str
    state: WireState
    address: WireAddress
    parent_id: str | None
    actor_id: PositiveInt | None


class WireUserScope(WireModel):
    type: Literal["user"] = "user"
    user_id: int


class WireGuildScope(WireModel):
    type: Literal["guild"] = "guild"
    guild_id: int


class WireUserGuildScope(WireModel):
    type: Literal["user_guild"] = "user_guild"
    user_id: int
    guild_id: int


class WireGlobalScope(WireModel):
    type: Literal["global"] = "global"


class WireCustomScope(WireModel):
    type: Literal["custom"] = "custom"
    value: Any


class WireSessionKey(WireModel):
    name: str = Field(min_length=1)
    scope: Annotated[
        WireUserScope | WireGuildScope | WireUserGuildScope | WireGlobalScope | WireCustomScope,
        Field(discriminator="type"),
    ]


class WireSession(WireModel):
    protocol: Literal[1]
    id: str
    key: WireSessionKey
    actor_id: PositiveInt | None
    opened_at: float = Field(allow_inf_nan=False)
    expires_at: float | None = Field(allow_inf_nan=False)
    message_roots: list[WireSessionRoot]
    members: list[PositiveInt]
    capacity: Annotated[int, Field(gt=0)] | None
    quota: Annotated[int, Field(gt=0)] | None
    domain: Annotated[str, Field(min_length=1)] | None


class WireSessionSnapshot(WireModel):
    """The admission facts stored beside a session record, readable without decoding it."""

    # Older writers may have added fields that admission does not read.
    model_config = ConfigDict(extra="ignore", strict=True)

    id: str = Field(min_length=1)
    opened_at: float = Field(allow_inf_nan=False)
    key: WireSessionKey
    actor_id: PositiveInt | None = None
    members: list[PositiveInt]
    attachment_actors: list[PositiveInt] = Field(default_factory=list)
    durable: Literal[True] = True
