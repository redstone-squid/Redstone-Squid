"""Present real components in an isolated runtime and exercise their controls."""

from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Any, Literal, Self, Unpack, cast, overload

import discord
from discord.ext import commands
from squid_ui.content.entity import EntityRef
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import LayoutError
from squid_ui.ext.discord.config import Config
from squid_ui.ext.discord.delivery import DeliveryResult
from squid_ui.ext.discord.entities import entity_ref
from squid_ui.ext.discord.facade import Scope
from squid_ui.ext.discord.messages.root import AnyMessageRoot
from squid_ui.ext.discord.messages.wiring import _accepts_input, _EntityValues, control_id
from squid_ui.ext.discord.native_items import ColorPicker, OverflowItem
from squid_ui.ext.discord.queries import index_tree, query
from squid_ui.ext.discord.request import Request
from squid_ui.ext.discord.response import Presented, ResponseOverrides
from squid_ui.ext.discord.runtime import DiscordUIRuntime, install
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing.harness import InteractionHarness
from squid_ui.ext.discord.testing.payloads import assert_within_limits, iter_component_payloads, payload_texts
from squid_ui.planning.explain import Explanation
from squid_ui.runtime.definition import Component
from squid_ui.selectors import Match, Query, Selector, TreeIndex, select

_BUTTONS = {discord.ComponentType.button.value, OverflowItem.COMPONENT_TYPE}
_ENTITY_MENUS = {5, 6, 7, 8}
_MENUS = {3} | _ENTITY_MENUS


@dataclass(frozen=True, slots=True)
class StagedControl:
    """One button or menu in a delivered message."""

    payload: Mapping[str, Any]
    key: str | None
    """Its semantic key, or None when the root does not handle it, as with a link or a route."""
    generation: int | None = None
    message_id: int | None = None

    @classmethod
    def all_of(cls, root: AnyMessageRoot, message_id: int | None = None) -> list[Self]:
        """Every button and menu that `root` shows, over all its messages, in reading order.

        `message_id` is the root's first message. The later ones know their own.
        """
        publication = root._presenter.publication
        views = [
            (publication.view, root.generation, message_id),
            *((live.view, live.generation, live.message_id) for live in publication.continuations if live.sent),
        ]
        found: list[Self] = []
        for view, live_generation, message in views:
            if view is None:
                continue
            # A rebasing control's id carries no generation, and neither does a press on it.
            handled = {
                control_id(root.id, generation, key): (key, generation)
                for key in root.snapshot().handler_keys
                for generation in (live_generation, None)
            }
            for payload in iter_component_payloads(view.to_components()):
                if payload.get("type") in _BUTTONS | _MENUS:
                    key, generation = handled.get(payload.get("custom_id", ""), (None, None))
                    found.append(cls(payload, key, generation, message))
        return found

    @classmethod
    def named(cls, name: str, controls: Sequence[Self]) -> Self:
        """The one control that a reader would call `name`."""
        matches = [control for control in controls if control.name == name]
        if len(matches) == 1:
            return matches[0]
        if matches:
            message = f"{len(matches)} controls are called {name!r}; tell them apart with a selector"
        else:
            message = f"no control is called {name!r}; on screen: {', '.join(repr(c.name) for c in controls) or 'none'}"
        raise LookupError(message)

    @property
    def custom_id(self) -> str | None:
        return cast(str | None, self.payload.get("custom_id"))

    @property
    def name(self) -> str | None:
        """What a reader would call it: its label, a menu's placeholder, or else its emoji."""
        emoji = cast(Mapping[str, Any], self.payload.get("emoji") or {})
        return cast(str | None, self.payload.get("label") or self.payload.get("placeholder") or emoji.get("name"))

    @property
    def label(self) -> str | None:
        """The rendered label, when this control has one."""
        return cast(str | None, self.payload.get("label"))

    @property
    def enabled(self) -> bool:
        return not self.payload.get("disabled", False)

    @property
    def options(self) -> Mapping[str, str]:
        """The label of each option that a menu shows, by its key."""
        return {option["value"]: option["label"] for option in self.payload.get("options", ())}


class StagedForm:
    """A generated Discord modal whose authority ends after ``submit()``."""

    def __init__(
        self,
        modal: discord.ui.Modal,
        *,
        client: discord.Client,
        user_id: int,
        message_id: int = 99,
        ephemeral: bool = False,
        check: Callable[[], None] | None = None,
    ) -> None:
        self.modal = modal
        self._check = check
        assert_within_limits(modal)
        self._client = client
        self._user_id = user_id
        self._message_id = message_id
        self._ephemeral = ephemeral
        self._submitted = False

    async def submit(self, values: Mapping[str, object]) -> InteractionHarness:
        """Submit once, keeping omitted defaults and treating an empty selection as a clear.

        Entity defaults are EntityRef values because no guild cache is available.
        """
        if self._submitted:
            message = "this staged form was already submitted"
            raise RuntimeError(message)
        fields: dict[str, discord.ui.Item[Any]] = {}
        for match in query(self.modal, select(discord.ui.Item).has_attr("custom_id")).all():
            item = match.node
            key = getattr(item, "custom_id", None)
            if isinstance(key, str):
                fields[key] = item
        # Leave the modal untouched if a misspelled field will force a retry.
        if unknown := values.keys() - fields.keys():
            names = ", ".join(sorted(unknown))
            message = f"staged form has no fields: {names}"
            raise KeyError(message)
        for key, item in fields.items():
            if key in values:
                value = values[key]
            elif isinstance(item, discord.ui.RadioGroup | discord.ui.CheckboxGroup | discord.ui.Select):
                value = [option.value for option in item.options if option.default]
            elif isinstance(
                item,
                discord.ui.UserSelect | discord.ui.RoleSelect | discord.ui.ChannelSelect | discord.ui.MentionableSelect,
            ):
                value = [entity_ref(default) for default in item.default_values]
            else:
                continue
            if isinstance(item, discord.ui.TextInput):
                item._value = str(value)  # pyrefly: ignore[missing-attribute]
            elif isinstance(item, discord.ui.RadioGroup):
                selected = _sequence(value)
                item._value = str(selected[0]) if selected else None  # pyrefly: ignore[missing-attribute]
            elif isinstance(item, ColorPicker):
                item.value = cast(int | None, value)
            elif isinstance(item, discord.ui.Checkbox):
                item._value = bool(value)  # pyrefly: ignore[missing-attribute]
            elif isinstance(item, discord.ui.Select):
                item._values = [str(entry) for entry in _sequence(value)]  # pyrefly: ignore[missing-attribute]
            else:
                item._values = list(_sequence(value))  # pyright: ignore[reportAttributeAccessIssue]  # pyrefly: ignore[missing-attribute]
        interaction = InteractionHarness(
            client=self._client,
            user_id=self._user_id,
            message_id=self._message_id,
            ephemeral=self._ephemeral,
            interaction_type=discord.InteractionType.modal_submit,
        )
        self._submitted = True
        await self.modal.on_submit(cast(discord.Interaction, interaction.source))
        if self._check is not None:
            self._check()
        return interaction

    def assert_within_limits(self) -> None:
        """Check the generated modal against the supported serialization size limits."""
        assert_within_limits(self.modal)


def _sequence(value: object) -> Sequence[object]:
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return value
    return (value,)


class StagedUI[ComponentT: Component[ComponentsV2Target, Request[Any, Any]]]:
    """A facade-presented component; the stage context ends its root.

    A string names a control the way a reader would: by its label, a menu's placeholder, or
    its emoji when it has no text. An action raises if several controls match.
    """

    def __init__(
        self,
        result: Presented[ComponentT],
        *,
        client: discord.Client,
        user_id: int,
        interaction: InteractionHarness,
        layout_errors: list[LayoutError] | None = None,
    ) -> None:
        self._layout_errors = layout_errors if layout_errors is not None else []
        self.result = result
        self.component = result.component
        self.root = result.root
        self.session = result.session
        self.delivery = result.delivery
        self.interaction = interaction
        self._client = client
        self._user_id = user_id

    def index(self) -> TreeIndex:
        """Capture the currently delivered Discord views, including continuation messages.

        Pending candidates and undelivered component state are excluded. No refresh or
        render runs. Returned nodes are native Discord objects, not authored controls.
        """
        return index_tree(tuple(view for view, _, _ in self._views()))

    def explain(self, part: str | None = None) -> Explanation:
        """Explain why the last render did not fit one message, or why parts lost their preferred form.

        Print the result. `part` is an authored key; omit it to cover the whole screen.
        """
        return self.root._presenter.explain(part)

    @overload
    def query[T](
        self,
        selector: Selector[T],
        *,
        view: object | None = None,
        within: Match[Any] | None = None,
        include_scope: bool = False,
        localization: Localization = NEUTRAL,
    ) -> Query[T]: ...

    @overload
    def query(
        self,
        selector: str,
        *,
        types: Mapping[str, type] | None = None,
        view: object | None = None,
        within: Match[Any] | None = None,
        include_scope: bool = False,
        localization: Localization = NEUTRAL,
    ) -> Query[object]: ...

    def query[T](
        self,
        selector: Selector[T] | str,
        *,
        types: Mapping[str, type] | None = None,
        view: object | None = None,
        within: Match[Any] | None = None,
        include_scope: bool = False,
        localization: Localization = NEUTRAL,
    ) -> Query[T] | Query[object]:
        """Inspect delivered native controls without rendering or refreshing.

        Pass view explicitly to inspect a candidate view or a previously captured
        index. Use the same index for scoped queries and order comparisons.
        """
        captured = self.index() if view is None else view
        if isinstance(selector, str):
            return query(
                captured,
                selector,
                types=types,
                within=within,
                include_scope=include_scope,
                localization=localization,
            )
        if types is not None:
            message = "types is only supported for string selectors"
            raise ValueError(message)
        return query(captured, selector, within=within, include_scope=include_scope, localization=localization)

    def texts(self) -> list[str]:
        """Return display texts from the current serialized Discord payload.

        A root that spread over several messages returns their texts in reading order.
        """
        return [text for view, _, _ in self._views() for text in payload_texts(view)]

    def has_text(self, text: str) -> bool:
        """Check for a substring within a single delivered text display."""
        return any(text in content for content in self.texts())

    def is_visible(
        self, name: str | StagedControl | None = None, *, selector: Selector[Any] | str | None = None
    ) -> bool:
        """Check whether a match is present in any delivered message, even if disabled."""
        return self._matches(name, selector, enabled_only=False)

    def is_enabled(
        self, name: str | StagedControl | None = None, *, selector: Selector[Any] | str | None = None
    ) -> bool:
        """Check whether any matching control is visible and enabled."""
        return self._matches(name, selector, enabled_only=True)

    def _matches(
        self, name: str | StagedControl | None, selector: Selector[Any] | str | None, *, enabled_only: bool
    ) -> bool:
        if name is not None and selector is None:
            return any(
                (control.custom_id == name.custom_id if isinstance(name, StagedControl) else control.name == name)
                and (control.enabled or not enabled_only)
                for control in self.controls()
            )
        if selector is not None and name is None:
            matches = self.query(selector)
            if not enabled_only:
                return matches.exists()
            return any(getattr(match.node, "disabled", None) is False for match in matches.all())
        message = "expected exactly one of name or selector"
        raise TypeError(message)

    def controls(self) -> list[StagedControl]:
        """Every button and menu on screen, in reading order."""
        return StagedControl.all_of(self.root, self.delivery.message_id)

    def control(self, name: str) -> StagedControl:
        """Capture the one control on screen with this name."""
        return StagedControl.named(name, self.controls())

    def _live(self, target: str | StagedControl) -> tuple[StagedControl, str]:
        """A control that is on screen and enabled, with the key that handles it."""
        if isinstance(target, str):
            control = self.control(target)
        else:
            control = next((item for item in self.controls() if item.custom_id == target.custom_id), None)
            if control is None:
                message = f"the captured control {target.name!r} is no longer on screen"
                raise LookupError(message)
        if control.key is None:
            message = f"control {control.name!r} has no staged action"
            raise ValueError(message)
        if not control.enabled:
            message = f"control {control.name!r} is disabled"
            raise ValueError(message)
        return control, control.key

    def _press_source(self, message_id: int | None, user_id: int | None) -> InteractionHarness:
        actor = self._user_id if user_id is None else user_id
        return InteractionHarness(
            user_id=actor,
            client=self._client,
            message_id=self.interaction.message_harness.id if message_id is None else message_id,
            ephemeral=bool(self.delivery.ephemeral),
        )

    def _selected_button(self, selector: Selector[Any] | str) -> StagedControl:
        button = self.query(selector).one().node
        if not isinstance(button, discord.ui.Button | OverflowItem):
            message = f"selector {selector!r} did not match a button"
            raise TypeError(message)
        return next(control for control in self.controls() if control.custom_id == button.custom_id)

    @overload
    async def press(self, name: str | StagedControl, *, user_id: int | None = None) -> InteractionHarness: ...

    @overload
    async def press(self, *, selector: Selector[Any] | str, user_id: int | None = None) -> InteractionHarness: ...

    @overload
    async def press(
        self, name: str | StagedControl, *, expect: Literal["form"], user_id: int | None = None
    ) -> StagedForm: ...

    @overload
    async def press(
        self, *, selector: Selector[Any] | str, expect: Literal["form"], user_id: int | None = None
    ) -> StagedForm: ...

    async def press(
        self,
        name: str | StagedControl | None = None,
        *,
        selector: Selector[Any] | str | None = None,
        user_id: int | None = None,
        expect: Literal["form"] | None = None,
    ) -> InteractionHarness | StagedForm:
        """Press the button with this label, a captured control, or the one button matching a selector.

        A captured control must still have its original rendered ID.
        Pass expect="form" to require exactly one modal and return it for submission.
        """
        if (name is None) == (selector is None):
            message = "Specify exactly one of name or selector"
            raise TypeError(message)
        target = self._selected_button(selector) if selector is not None else name
        assert target is not None
        control, key = self._live(target)
        if control.payload["type"] not in _BUTTONS:
            message = f"control {control.name!r} is not a button"
            raise TypeError(message)
        interaction = self._press_source(control.message_id, user_id)
        await self.root.dispatch(key, cast(discord.Interaction, interaction.source), generation=control.generation)
        self.assert_within_limits()
        return interaction if expect is None else self._opened_form(control, interaction)

    def _opened_form(self, control: StagedControl, interaction: InteractionHarness) -> StagedForm:
        records = interaction.modals
        if len(records) != 1 or not records[0].args or not isinstance(records[0].args[0], discord.ui.Modal):
            message = f"control {control.name!r} did not open exactly one modal"
            raise AssertionError(message)
        return StagedForm(
            records[0].args[0],
            client=self._client,
            user_id=interaction.user.id,
            message_id=interaction.message_harness.id,
            ephemeral=interaction.message_harness.flags.ephemeral,
            check=self.assert_within_limits,
        )

    def _menu(self, options: Sequence[object]) -> StagedControl:
        """The one menu that offers these options."""
        menus = [control for control in self.controls() if control.payload["type"] in _MENUS]
        if options:
            entities = isinstance(options[0], EntityRef)
            menus = [
                menu
                for menu in menus
                if (
                    menu.payload["type"] in _ENTITY_MENUS
                    if entities
                    else set(menu.options.values()).issuperset(options)
                )
            ]
        if len(menus) != 1:
            message = f"{len(menus) or 'no'} menus offer {list(options)!r}; name one with menu="
            raise LookupError(message)
        return menus[0]

    @overload
    async def select(
        self,
        options: Sequence[str] | Sequence[EntityRef],
        *,
        menu: str | StagedControl | None = None,
        user_id: int | None = None,
    ) -> InteractionHarness: ...

    @overload
    async def select(
        self,
        options: Sequence[str] | Sequence[EntityRef],
        *,
        menu: str | StagedControl | None = None,
        expect: Literal["form"],
        user_id: int | None = None,
    ) -> StagedForm: ...

    async def select(
        self,
        options: Sequence[str] | Sequence[EntityRef],
        *,
        menu: str | StagedControl | None = None,
        user_id: int | None = None,
        expect: Literal["form"] | None = None,
    ) -> InteractionHarness | StagedForm:
        """Choose options by their labels, or native entities by reference, and submit the menu.

        Name the menu when several offer the same options. Entity references use integer
        Discord IDs. Staging supplies no resolved guild objects.
        Pass expect="form" to require exactly one modal and return it for submission.
        """
        control, key = self._live(menu if menu is not None else self._menu(options))
        selection: list[str] | _EntityValues
        match control.payload["type"]:
            case 3:
                if isinstance(options, str) or not all(isinstance(option, str) for option in options):
                    message = f"menu {control.name!r} requires a sequence of option labels"
                    raise TypeError(message)
                labels = list(control.options.values())
                if any(labels.count(option) != 1 for option in cast(Sequence[str], options)):
                    message = f"menu {control.name!r} must offer each of {options!r} once; it has {labels}"
                    raise ValueError(message)
                selection = [list(control.options)[labels.index(option)] for option in cast(Sequence[str], options)]
            case 5 | 6 | 7 | 8:
                if not all(isinstance(option, EntityRef) for option in options):
                    message = f"menu {control.name!r} requires EntityRef values"
                    raise TypeError(message)
                selection = _EntityValues(tuple(cast(Sequence[EntityRef], options)), ())
            case _:
                message = f"control {control.name!r} is not a menu"
                raise TypeError(message)
        if not _accepts_input(self.root._presenter.publication.control(key), selection):
            message = f"menu {control.name!r} does not accept this selection"
            raise ValueError(message)
        interaction = self._press_source(control.message_id, user_id)
        await self.root.dispatch(
            key, cast(discord.Interaction, interaction.source), selection, generation=control.generation
        )
        self.assert_within_limits()
        return interaction if expect is None else self._opened_form(control, interaction)

    def assert_within_limits(self) -> None:
        """Check the current view against the supported serialization size limits."""
        if self._layout_errors:
            error = self._layout_errors.pop(0)
            raise error
        if not self.root.finished:
            for view, _, _ in self._views():
                assert_within_limits(view)

    def _view(self) -> discord.ui.LayoutView:
        view = self.root._presenter.publication.view  # pyrefly: ignore[missing-attribute]
        if not isinstance(view, discord.ui.LayoutView):
            message = "the staged root has no current Components V2 view"
            raise TypeError(message)
        return view

    def _views(self) -> list[tuple[discord.ui.LayoutView, int, int | None]]:
        """Each message's live view, generation and delivery ID."""
        views: list[tuple[discord.ui.LayoutView, int, int | None]] = [
            (self._view(), self.root.generation, self.delivery.message_id)
        ]
        views.extend(
            (live.view, live.generation, live.message_id)
            for live in self.root._presenter.publication.continuations
            if live.sent and isinstance(live.view, discord.ui.LayoutView)
        )
        return views


def _owner_config(owner: object, configured: Config | None) -> Config:
    if configured is not None:
        return configured
    ui = getattr(owner, "ui", None)
    if isinstance(ui, Scope):
        return ui.runtime.config
    if isinstance(ui, DiscordUIRuntime):
        return ui.config
    return Config()


async def press_label(
    root: AnyMessageRoot, name: str, interaction: discord.Interaction, *, generation: int | None = None
) -> None:
    """Press the one button with this label, for tests that build their own interaction or send their own root."""
    control = StagedControl.named(name, StagedControl.all_of(root))
    assert control.key is not None, f"control {name!r} has no action"
    await root.dispatch(control.key, interaction, generation=generation)


@asynccontextmanager
async def stage[ComponentT: Component[ComponentsV2Target, Request[Any, Any]]](
    content: ComponentT,
    *,
    owner: object | None = None,
    user_id: int = 1,
    config: Config | None = None,
    **overrides: Unpack[ResponseOverrides],
) -> AsyncGenerator[StagedUI[ComponentT]]:
    """Present a component in an isolated UI runtime for the context's lifetime.

    For example, ``async with stage(screen) as ui`` lets a test call
    ``await ui.press("Save")`` and inspect ``ui.texts()``. Exit closes the runtime and
    its message roots, even if an assertion fails.
    """
    client = commands.Bot(command_prefix="!", intents=discord.Intents.none())
    if owner is None:
        owner = object()
    configured = _owner_config(owner, config)
    layout_errors: list[LayoutError] = []

    async def observe(request: Request[Any], error: Exception, result: DeliveryResult | None, source: str) -> None:
        if isinstance(error, LayoutError):
            layout_errors.append(error)
        if configured.errors.observe is not None:
            await configured.errors.observe(request, error, result, source)

    runtime = install(client, replace(configured, errors=replace(configured.errors, observe=observe)))
    client.ui = runtime  # type: ignore[attr-defined]
    scope = runtime.scope(owner)
    interaction = InteractionHarness(
        client=client, user_id=user_id, interaction_type=discord.InteractionType.application_command
    )
    try:
        async with runtime.running():
            result = await (await scope.request(interaction.source)).respond(content, **overrides)
            if layout_errors:
                raise layout_errors.pop(0)
            if not isinstance(result, Presented):
                message = f"staging live content produced {type(result).__name__}"
                raise TypeError(message)
            staged = StagedUI(
                result,
                client=client,
                user_id=user_id,
                interaction=interaction,
                layout_errors=layout_errors,
            )
            staged.assert_within_limits()
            yield staged
    finally:
        await client.close()
