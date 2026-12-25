"""Scene controls wired to discord.py: mounted views, buttons, and selects.

Each wired control carries its message root and binding key, then forwards clicks to
:meth:`MessageRoot.dispatch`. A control whose action does not rebase also carries its
render generation, so the root can reject a press on an outdated draw.
"""

import asyncio
import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, TypedDict, override

import discord

# `discord.ui.select` names the decorator, so the submodule holding `BaseSelect` is only
# reachable by importing from it directly.
from discord.ui.select import BaseSelect
from discord.ui.view import BaseView, ViewStore
from squid_ui.content.entity import EntityRef, EntityType
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.emoji import discord_emoji
from squid_ui.ext.discord.entities import CONVERSATION_TYPES, default_value, entity_ref
from squid_ui.ext.discord.native_items import OverflowItem
from squid_ui.ext.discord.rendering.controls import RoutedItem, RoutedSelectItem, select_option
from squid_ui.interactions import ActionBinding, ActionMode

if TYPE_CHECKING:
    from squid_ui.ext.discord.messages.root import AnyMessageRoot


_MOUNTED_DISPATCH = object()


class _MountedBehaviour(BaseView):
    """What a mounted view does, independently of which components it holds.

    A mixin over discord.py's `BaseView`, which both `View` and `LayoutView` derive from, so
    the two mounted views differ in exactly one thing: their component vocabulary. Timeout,
    dispatchability, the error hook, and the mount back-reference are the same behaviour in
    both message modes, and a second copy of them would be a second thing to keep in step.
    """

    _root: AnyMessageRoot
    _store: ViewStore | None = None

    def __init__(self, message_root: AnyMessageRoot, timeout: float | None) -> None:
        super().__init__(timeout=timeout)
        self._root = message_root

    @override
    def _start_listening_from_store(self, store: ViewStore) -> None:
        super()._start_listening_from_store(store)
        self._store = store

    def succeed(self, predecessor: BaseView) -> None:
        """Stop `predecessor`, the view this one replaces on its message.

        discord.py unregisters a stopped view's control ids from the message even when its
        successor holds them too, as every rebasing control does. Filing this view again
        keeps those controls routed.
        """
        predecessor.stop()
        if self._store is not None and not self.is_finished():
            self._store.add_view(self, self._cache_key)

    @override
    def _dispatch_item(self, item: discord.ui.Item[Any], interaction: discord.Interaction) -> asyncio.Task[None] | None:
        task = super()._dispatch_item(item, interaction)
        if task is not None:
            # The gateway emits on_interaction immediately after this synchronous lookup.
            # Claim even a slow callback before the unmatched-control fallback can run.
            interaction.extras[_MOUNTED_DISPATCH] = True
        return task

    @override
    async def on_timeout(self) -> None:
        try:
            await self._root.handle_timeout()
        except Exception as error:
            # Shutdown already logged and stored this failure for explicit waiters.
            # discord.py does not retrieve exceptions from its timeout callback task.
            if error is not self._root._shutdown.error:
                raise

    @override
    def is_dispatchable(self) -> bool:
        # A mount wants storing even when it draws nothing dispatchable, because
        # `store_view` is gated on this and `add_view` is what starts the timeout task.
        # A document of nothing but routed controls would otherwise never time out.
        return True

    @override
    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item[Any]) -> None:
        await self._root._dispatch_failed(interaction, error, f"item:{type(item).__name__}")


class MountedView(_MountedBehaviour, discord.ui.LayoutView):
    """One render generation of a mounted component, as a Components V2 message."""


class ClassicMountedView(_MountedBehaviour, discord.ui.View):
    """One render generation of a mounted component, as a classic message's controls."""


type AnyMountedView = MountedView | ClassicMountedView


def control_id(message_root_id: str, generation: int | None, key: str) -> str:
    """The control id for ``key``, within Discord's 100-char limit.

    Discord refuses a press on an id the message no longer holds and shows the actor
    "This interaction failed" without telling the bot. A press made just after a redraw
    reaches Discord before the actor's client shows the redraw, so a rebasing control,
    whose press runs the current binding anyway, passes no generation and keeps its id
    across draws. Other controls carry their generation, so a press on an outdated draw
    is refused rather than run against a screen the actor has not seen.

    Nested components produce long dotted keys, and truncating those makes two controls
    collide — Discord rejects the message and, worse, a click could route to the wrong
    handler. Digest the key instead; dispatch itself goes by the in-process key.
    """
    prefix = f"ctl:{message_root_id}:{'-' if generation is None else generation}:"
    custom_id = f"{prefix}{key}"
    if len(custom_id) <= 100:
        return custom_id
    return f"{prefix}#{hashlib.blake2s(key.encode()).hexdigest()[:12]}"


class _WiredButton(discord.ui.Button[AnyMountedView]):
    def __init__(self, node: scene.Button, message_root: AnyMessageRoot, key: str, generation: int | None) -> None:
        super().__init__(
            style=getattr(discord.ButtonStyle, node.style.value),
            label=node.label,
            emoji=discord_emoji(node.emoji),
            disabled=node.disabled,
            custom_id=control_id(message_root.id, generation, key),
        )
        self._root = message_root
        self._key = key
        self._generation = generation

    @override
    async def callback(self, interaction: discord.Interaction) -> None:
        await self._root.dispatch(self._key, interaction, generation=self._generation)


class _WiredSelect(discord.ui.Select[AnyMountedView]):
    def __init__(self, node: scene.Select, message_root: AnyMessageRoot, key: str, generation: int | None) -> None:
        super().__init__(
            placeholder=node.placeholder,
            min_values=node.min_values,
            max_values=node.max_values,
            disabled=node.disabled,
            custom_id=control_id(message_root.id, generation, key),
            options=[select_option(option) for option in node.options],
        )
        self._root = message_root
        self._key = key
        self._generation = generation

    @override
    async def callback(self, interaction: discord.Interaction) -> None:
        await self._root.dispatch(self._key, interaction, self.values, generation=self._generation)


@dataclass(frozen=True, slots=True)
class _EntityValues:
    refs: tuple[EntityRef, ...]
    resolved: tuple[object, ...]


type _SelectionValues = list[str] | _EntityValues | None


def _accepts_input(control: scene.Button | scene.Select | scene.EntitySelect | None, values: _SelectionValues) -> bool:
    """Check a submission against the live control before it can consume a guard."""
    if control is None or control.disabled:
        return False
    match control, values:
        case scene.Button(), None:
            return True
        case scene.Select(), list() as selected:
            if not control.min_values <= len(selected) <= control.max_values:
                return False
            unique = set(selected)
            return len(unique) == len(selected) and unique.issubset(option.value for option in control.options)
        case scene.EntitySelect(), _EntityValues(refs=refs):
            return (
                control.min_values <= len(refs) <= control.max_values
                and len(set(refs)) == len(refs)
                and all(isinstance(ref.id, int) and control.entity_type.supports(ref.kind) for ref in refs)
            )
        case _:
            return False


class _EntityDispatch:
    _root: AnyMessageRoot
    _key: str
    _generation: int | None

    def _wire(self, message_root: AnyMessageRoot, key: str, generation: int | None) -> None:
        self._root = message_root
        self._key = key
        self._generation = generation

    async def _dispatch(self, interaction: discord.Interaction, values: Sequence[object]) -> None:
        resolved = tuple(values)
        await self._root.dispatch(
            self._key,
            interaction,
            _EntityValues(tuple(entity_ref(value) for value in resolved), resolved),
            generation=self._generation,
        )


class _EntitySelectKwargs(TypedDict):
    """The constructor arguments every entity select shares.

    Spelled out rather than left as `dict[str, object]` because these are splatted into four
    different discord.py select constructors, and an erased mapping makes every parameter of
    every one of them unverifiable.
    """

    placeholder: str | None
    min_values: int
    max_values: int
    disabled: bool
    custom_id: str
    default_values: list[discord.SelectDefaultValue]


def _entity_kwargs(
    node: scene.EntitySelect, message_root: AnyMessageRoot, key: str, generation: int | None
) -> _EntitySelectKwargs:
    return {
        "placeholder": node.placeholder,
        "min_values": node.min_values,
        "max_values": node.max_values,
        "disabled": node.disabled,
        "custom_id": control_id(message_root.id, generation, key),
        "default_values": [default_value(value) for value in node.default_values],
    }


class _WiredUserSelect(_EntityDispatch, discord.ui.UserSelect[AnyMountedView]):
    @override
    async def callback(self, interaction: discord.Interaction) -> None:
        await self._dispatch(interaction, self.values)


class _WiredRoleSelect(_EntityDispatch, discord.ui.RoleSelect[AnyMountedView]):
    @override
    async def callback(self, interaction: discord.Interaction) -> None:
        await self._dispatch(interaction, self.values)


class _WiredChannelSelect(_EntityDispatch, discord.ui.ChannelSelect[AnyMountedView]):
    @override
    async def callback(self, interaction: discord.Interaction) -> None:
        await self._dispatch(interaction, self.values)


class _WiredMentionableSelect(_EntityDispatch, discord.ui.MentionableSelect[AnyMountedView]):
    @override
    async def callback(self, interaction: discord.Interaction) -> None:
        await self._dispatch(interaction, self.values)


def _wired_entity_select(
    node: scene.EntitySelect, message_root: AnyMessageRoot, key: str, generation: int | None
) -> BaseSelect[Any]:
    kwargs = _entity_kwargs(node, message_root, key, generation)
    if node.entity_type is EntityType.USER:
        item = _WiredUserSelect(**kwargs)
    elif node.entity_type is EntityType.ROLE:
        item = _WiredRoleSelect(**kwargs)
    elif node.entity_type is EntityType.CONVERSATION:
        try:
            channel_types = [CONVERSATION_TYPES[value] for value in node.conversation_types]
        except KeyError as error:
            message = f"discord.py does not support conversation type {error.args[0].value!r}"
            raise DrawInvariantError(message) from error
        item = _WiredChannelSelect(channel_types=channel_types, **kwargs)
    else:
        item = _WiredMentionableSelect(**kwargs)
    item._wire(message_root, key, generation)
    return item


@dataclass(slots=True)
class _Wiring:
    """Wire a drawn scene's controls to one root at one render generation.

    Every draw of a root uses one: new candidates, the renewal screen, and repaints of
    the confirmed scene. A busy repaint names the pressed control in `relabel` to show
    its pending label; disabling the controls is left to `_disable_controls`. `keys` records
    each binding the renderer wired, so a draw can check it matches its plan.
    """

    root: AnyMessageRoot
    generation: int
    relabel: tuple[str, str] | None = None
    keys: set[str] = field(default_factory=set)

    def __call__(
        self, node: scene.Button | scene.Select | scene.EntitySelect, binding: ActionBinding
    ) -> discord.ui.Item[Any]:
        key = binding.key
        self.keys.add(key)
        generation = None if binding.mode is ActionMode.REBASE else self.generation
        if isinstance(node, scene.Button):
            if self.relabel is not None and self.relabel[0] == key:
                node = replace(node, label=self.relabel[1])
            return _WiredButton(node, self.root, key, generation)
        if self.relabel is not None and self.relabel[0] == key:
            node = replace(node, placeholder=self.relabel[1])
        if isinstance(node, scene.EntitySelect):
            return _wired_entity_select(node, self.root, key, generation)
        return _WiredSelect(node, self.root, key, generation)


def _disable_controls(view: discord.ui.LayoutView | discord.ui.View, *, keep_routed: bool = False) -> None:
    """Disable every control except links. ``keep_routed`` also leaves controls that go to a route as drawn."""
    children = view.walk_children() if isinstance(view, discord.ui.LayoutView) else view.children
    for item in children:
        target = item.item if isinstance(item, discord.ui.DynamicItem) else item
        if isinstance(target, discord.ui.Button | OverflowItem) and target.url is not None:
            continue
        control = target.button if isinstance(target, OverflowItem) else target
        if keep_routed and isinstance(control, RoutedItem | RoutedSelectItem):
            continue
        if isinstance(target, discord.ui.Button | discord.ui.Select) or hasattr(target, "disabled"):
            # Guarded by `hasattr`, which neither checker narrows through.
            target.disabled = True  # pyright: ignore[reportAttributeAccessIssue]  # pyrefly: ignore
