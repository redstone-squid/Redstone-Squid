"""Describe a render target: its protocol dialect, the adapter library that realizes it, and the renderer contract."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Protocol, Self

from squid_ui import scene
from squid_ui.errors import DrawInvariantError, LayoutInvariantError
from squid_ui.planning.identity import stable_fingerprint
from squid_ui.planning.resources import EMPTY_COST as EMPTY_COST
from squid_ui.planning.resources import ResourceCost as ResourceCost
from squid_ui.planning.resources import TargetLimits
from squid_ui.scene.model import JsonValue
from squid_ui.target_types import Axis
from squid_ui.target_types import ExtensionKind as ExtensionKind

if TYPE_CHECKING:
    from squid_ui.authoring.semantic import DocumentLike
    from squid_ui.content.text import Localization
    from squid_ui.interactions.forms import FormSpec
    from squid_ui.planning.composition import TargetRules
    from squid_ui.planning.composition_input import InputPreparation
    from squid_ui.planning.pagination.navigation import NavFactory
    from squid_ui.planning.result import PlanResult
    from squid_ui.target_types import Renderable


class FormPlanner(Protocol):
    """Prepare a declared form for presentation without constructing frontend controls."""

    def __call__(
        self, spec: FormSpec, *, target: PlanningTarget[Any, Any, Any, Any], localization: Localization, strict: bool
    ) -> object: ...


@dataclass(frozen=True, slots=True)
class PreparedExtension[ResourceT]:
    """An extension's measured cost, portable scene payload, and live renderer resource.

    The resource remains process-local; only the scene payload is serialized.
    The caller controls how often the adapter prepares it.
    """

    cost: ResourceCost
    scene_payload: Mapping[str, JsonValue]
    resource: ResourceT


class ExtensionAdapter[PayloadT, ResourceT](Protocol):
    """Prepare a logical extension payload for target planning and drawing."""

    def prepare(self, payload: PayloadT) -> PreparedExtension[ResourceT]: ...


def extension_capability(kind: str) -> str:
    """Return the shared capability name for an extension kind."""
    return f"extension.{kind}"


class AdapterProfileView[FamilyT](Protocol):
    """Adapter information a renderer reads when checking SDK support."""

    @property
    def family(self) -> type[FamilyT]: ...

    @property
    def name(self) -> str: ...

    @property
    def version_expression(self) -> str: ...

    @property
    def capabilities(self) -> frozenset[str]: ...


@dataclass(frozen=True, slots=True)
class AdapterProfile[AdapterT]:
    """Verified behavior supplied by one library family and version range."""

    escape_text: Callable[[str], str] | None = field(default=None, kw_only=True, repr=False, compare=False)
    """Escape literal text for the protocol's Markdown serializer."""

    frontend: str | None = field(default=None, kw_only=True)
    """Dispatch identity used to select frontend-specific callback implementations."""
    form_planner: FormPlanner | None = field(default=None, kw_only=True, repr=False, compare=False)
    """Optional preparation for forms opened from this adapter's message controls."""

    family: type[AdapterT]
    name: str
    version_expression: str
    capabilities: frozenset[str] = frozenset()
    extensions: Mapping[str, ExtensionAdapter[Any, Any]] = field(default_factory=dict)
    """Extension adapters keyed by wire name. Each kind has its own payload and resource types."""

    def __post_init__(self) -> None:
        if not self.name:
            message = "adapter profile name cannot be empty"
            raise ValueError(message)
        if not self.version_expression:
            message = "adapter profile version expression cannot be empty"
            raise ValueError(message)
        object.__setattr__(self, "capabilities", frozenset(self.capabilities))
        object.__setattr__(self, "extensions", MappingProxyType(dict(sorted(self.extensions.items()))))

    @property
    def extension_capabilities(self) -> frozenset[str]:
        """Capabilities contributed by this profile's target extensions."""
        return frozenset(extension_capability(kind) for kind in self.extensions)

    def combine_capabilities(self, protocol: frozenset[str]) -> frozenset[str]:
        """Combine protocol, behavior, and extension capabilities."""
        return protocol | self.capabilities | self.extension_capabilities


class NativeInput(Protocol):
    """A target's native vocabulary visitor, scoped to one input preparation."""

    def visit(self, node: Renderable[Any]) -> Renderable[Any] | None: ...


@dataclass(frozen=True, slots=True)
class InputPolicy:
    """Vocabulary and sizing facts used before shared allocation search."""

    text_ladder: int = 1
    character_axis: bool = False
    native: Callable[[InputPreparation], NativeInput] | None = None
    budget_ladder: bool = False
    inspect: bool = True
    select_options_per_page: int | None = None


class TargetDialect[LimitsT: TargetLimits, BodyT: scene.Body, RenderTargetT](Protocol):
    """A target's identity, capabilities, limits, and scene contract."""

    id: str
    version: int

    @property
    def capabilities(self) -> frozenset[str]: ...

    @property
    def render_target(self) -> type[RenderTargetT]: ...

    body_type: type[BodyT]
    default_limits: LimitsT
    realizes_extensions: bool

    @property
    def navigation(self) -> NavFactory | None: ...

    def input_policy(self, limits: LimitsT) -> InputPolicy: ...

    def rules[R](self, document: DocumentLike[R], limits: LimitsT) -> TargetRules[R, Any, Any, BodyT, Any]:
        """Return the composition rules for one document within these limits.

        Payload, resource, and preparation types are private to the rules: the planner
        is generic over them, so only this boundary erases them.
        """
        ...


class TargetIdentity(Protocol):
    """Target identity and capabilities used by caching, diagnostics, and capability checks."""

    @property
    def id(self) -> str: ...

    @property
    def version(self) -> int: ...

    @property
    def triple(self) -> str: ...

    @property
    def fingerprint(self) -> str: ...

    @property
    def capabilities(self) -> frozenset[str]: ...


class PlanningTarget[LimitsT: TargetLimits, BodyT: scene.Body, RenderTargetT, AdapterT](TargetIdentity, Protocol):
    """Read-only target contract used by the planner and its backend."""

    @property
    def dialect(self) -> TargetDialect[LimitsT, BodyT, RenderTargetT]: ...

    @property
    def adapter(self) -> AdapterProfile[AdapterT]: ...

    @property
    def limits(self) -> LimitsT: ...

    @property
    def body_type(self) -> type[BodyT]: ...

    @property
    def extensions(self) -> Mapping[str, ExtensionAdapter[Any, Any]]: ...

    @property
    def capacities(self) -> Mapping[Axis, int]: ...

    def reserve(self, cost: ResourceCost) -> Self: ...


@dataclass(frozen=True, slots=True)
class Target[LimitsT: TargetLimits, BodyT: scene.Body, RenderTargetT, AdapterT]:
    """Describe the display format and renderer library a layout is being planned for.

    The dialect defines the scene body, supported widgets, and planner backend. The
    adapter profile names the library that will render that body and the behaviors
    it supports. For example, Discord Components V2 and classic messages are separate
    dialects that can use the same discord.py adapter family.

    Capabilities come from both declarations, while limits records the space available
    for this plan. A reservation reduces those limits without changing the dialect
    or adapter, so every planning stage sees the same remaining space.
    """

    dialect: TargetDialect[LimitsT, BodyT, RenderTargetT]
    adapter: AdapterProfile[AdapterT]
    limits: LimitsT
    selected_adapter_capabilities: frozenset[str] | None = None
    """The adapter capabilities planning was frozen to, when a snapshot recorded a subset."""
    _fingerprint: str = field(init=False, repr=False, compare=False, metadata={"stable_identity": False})

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "_fingerprint",
            stable_fingerprint(
                (
                    self.dialect.id,
                    self.dialect.version,
                    sorted(self.protocol_capabilities),
                    self.adapter.name,
                    self.adapter.frontend,
                    sorted(self.adapter_capabilities),
                    self.limits.digest(),
                )
            ),
        )

    @property
    def id(self) -> str:
        return self.dialect.id

    @property
    def version(self) -> int:
        return self.dialect.version

    @property
    def render_target(self) -> type[RenderTargetT]:
        return self.dialect.render_target

    @property
    def body_type(self) -> type[BodyT]:
        return self.dialect.body_type

    @property
    def triple(self) -> str:
        """This target's full name: both axes, so two adapters for one protocol differ.

        Recorded by a durable mount, which must rebuild against the same budgets. A planned
        *scene* records the dialect id alone, because any renderer for that protocol may
        draw it.
        """
        return f"{self.dialect.id}+{self.adapter.name}"

    @property
    def extensions(self) -> Mapping[str, ExtensionAdapter[Any, Any]]:
        """The extension adapters in play, which a dialect that draws none never has."""
        if not self.dialect.realizes_extensions:
            return {}
        selected = self.selected_adapter_capabilities
        if selected is None:
            return self.adapter.extensions
        return {
            kind: adapter for kind, adapter in self.adapter.extensions.items() if extension_capability(kind) in selected
        }

    @property
    def protocol_capabilities(self) -> frozenset[str]:
        """What the dialect can draw, independent of who draws it."""
        return frozenset(self.dialect.capabilities)

    @property
    def adapter_capabilities(self) -> frozenset[str]:
        """Adapter behaviors and extensions selected for this effective target."""
        if self.selected_adapter_capabilities is not None:
            return self.selected_adapter_capabilities
        return self.adapter.capabilities | frozenset(extension_capability(kind) for kind in self.extensions)

    @property
    def capabilities(self) -> frozenset[str]:
        """Everything this target can do: the protocol's, the adapter's, and its extensions."""
        return self.protocol_capabilities | self.adapter_capabilities

    def restrict_adapter_capabilities(self, capabilities: frozenset[str]) -> Self:
        """Use the supplied adapter capabilities, leaving protocol capabilities unchanged.

        The caller must validate that these capabilities are supported by the
        current adapter; this method does not check subset membership.
        """
        if capabilities == self.adapter_capabilities:
            return self
        return replace(self, selected_adapter_capabilities=capabilities)

    @property
    def fingerprint(self) -> str:
        """A cached digest of target identity, capabilities, adapter identity, and limits.

        Recovery uses it to detect incompatible snapshots. It excludes live
        dialect and extension adapter objects, so changes to their implementations
        require an appropriate identity or version change.
        """
        return self._fingerprint

    def capacity(self, axis: Axis) -> int | None:
        """This target's remaining room on one axis, or None if it does not budget it."""
        return self.capacities.get(axis)

    @property
    def capacities(self) -> Mapping[Axis, int]:
        """Every message-wide budget by axis, after any reservation."""
        return self.limits.capacities

    def reserve(self, cost: ResourceCost) -> Self:
        """Return this target with every reserved resource withheld from its budget.

        A reservation is a smaller target, not a parameter threaded beside one: planning,
        adaptation, and measurement then all see the same room, and no stage can pick a
        strategy that fits the full budget but not the remaining one.
        """
        if not cost.values:
            return self
        unknown = sorted(set(cost.values) - set(self.capacities))
        if unknown:
            known = ", ".join(sorted(self.capacities)) or "none"
            # str() first: an Axis member reprs as `<Axis.X: 'x'>`, and this message names axes.
            message = f"target {self.triple!r} has no reservable resource {str(unknown[0])!r} (known: {known})"
            raise LayoutInvariantError(message)
        return replace(self, limits=self.limits.with_capacities(cost.values))


type AnyTarget = Target[Any, Any, Any, Any]
"""A target with erased type parameters for code that uses multiple target families."""


type AssetResolver = Callable[[scene.Asset], str | None]
"""Resolve planned asset metadata to a frontend-consumable reference, if available."""


def validate_scene[BodyT: scene.Body](
    document: scene.Scene[BodyT],
    dialect: TargetDialect[Any, BodyT, Any],
    *,
    plan: PlanResult[BodyT] | None = None,
) -> BodyT:
    """Check the scene before using a plan's bindings, assets or cached drawing program.

    A decoded copy can share the original plan when its wire representation matches.
    """
    if document.protocol != scene.Codec.protocol:
        message = f"renderer for {dialect.id!r} cannot draw scene protocol {document.protocol}"
        raise DrawInvariantError(message)
    if not isinstance(document.body, dialect.body_type):
        message = f"renderer for {dialect.id!r} cannot draw a {type(document.body).__name__} body"
        raise DrawInvariantError(message)
    if document.target != dialect.id:
        message = f"renderer for {dialect.id!r} cannot draw target {document.target!r}"
        raise DrawInvariantError(message)
    if document.target_version != dialect.version:
        message = f"renderer for {dialect.id!r} cannot draw target version {document.target_version}"
        raise DrawInvariantError(message)
    if (
        plan is not None
        and document is not plan.scene
        and scene.Codec.fingerprint(document) != plan.report.scene_fingerprint
    ):
        message = "the supplied plan belongs to a different scene"
        raise DrawInvariantError(message)
    return document.body


class Renderer[BodyT: scene.Body, OutputT](Protocol):
    """Draw a resolved scene without changing layout decisions.

    BodyT identifies the scene body this renderer accepts; OutputT identifies the
    frontend payload it produces. Plan resources carry runtime objects omitted from
    the serializable scene.
    """

    def draw(self, document: scene.Scene[BodyT], *, plan: PlanResult[BodyT] | None = None) -> OutputT: ...
