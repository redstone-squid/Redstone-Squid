"""Present real components in an isolated runtime and exercise their controls."""

from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Any, Literal, Unpack, cast, overload

import discord
from discord.ext import commands
from squid_ui.content.entity import EntityRef
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import LayoutError
from squid_ui.ext.discord.config import Config
from squid_ui.ext.discord.delivery import DeliveryResult
from squid_ui.ext.discord.entities import entity_ref
from squid_ui.ext.discord.facade import Scope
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


@dataclass(frozen=True, slots=True)
class StagedControl:
    """One currently rendered control selected by its semantic key."""

    key: str
    custom_id: str
    payload: Mapping[str, Any]

    @property
    def label(self) -> str | None:
        """The rendered label, when this control has one."""
        return cast(str | None, self.payload.get("label"))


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

    Control lookups and actions accept a full semantic key or a unique
    dot-delimited suffix.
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
        self, key: str | StagedControl | None = None, *, selector: Selector[Any] | str | None = None
    ) -> bool:
        """Check whether a match is present in any delivered message, even if disabled."""
        return self._matches(key, selector, enabled_only=False)

    def is_enabled(
        self, key: str | StagedControl | None = None, *, selector: Selector[Any] | str | None = None
    ) -> bool:
        """Check whether any matching control is visible and enabled."""
        return self._matches(key, selector, enabled_only=True)

    def _matches(
        self, key: str | StagedControl | None, selector: Selector[Any] | str | None, *, enabled_only: bool
    ) -> bool:
        if key is not None and selector is None:
            located = self._find(key)
            return located is not None and (not enabled_only or not located[0].payload.get("disabled", False))
        if selector is not None and key is None:
            matches = self.query(selector)
            if not enabled_only:
                return matches.exists()
            return any(getattr(match.node, "disabled", None) is False for match in matches.all())
        message = "expected exactly one of key or selector"
        raise TypeError(message)

    def control(self, key: str) -> StagedControl:
        """Select one currently rendered control by stable semantic key."""
        return self._located(key)[0]

    def _located(self, target: str | StagedControl) -> tuple[StagedControl, int | None, int | None]:
        """A control with the generation and message id a press on it would carry."""
        located = self._find(target)
        if located is not None:
            return located
        if isinstance(target, StagedControl):
            message = f"captured control {target.key!r} is not present in the delivered views"
            raise KeyError(message)
        available = ", ".join(self.root.snapshot().handler_keys)
        message = f"no rendered control {target!r}; available semantic keys: {available}"
        raise KeyError(message)

    def _find(self, target: str | StagedControl) -> tuple[StagedControl, int | None, int | None] | None:
        keys = self.root.snapshot().handler_keys
        key = target.key if isinstance(target, StagedControl) else target
        if isinstance(target, str) and key not in keys:
            matches = [candidate for candidate in keys if candidate.endswith(f".{key}")]
            if len(matches) > 1:
                message = f"ambiguous control {key!r}; matching semantic keys: {', '.join(matches)}"
                raise KeyError(message)
            if matches:
                key = matches[0]
        for view, live_generation, message_id in self._views():
            # A rebasing control's id carries no generation, and neither does a press on it.
            for generation in (live_generation, None):
                expected = control_id(self.root.id, generation, key)
                if isinstance(target, StagedControl) and expected != target.custom_id:
                    continue
                payloads = iter_component_payloads(view.to_components())
                payload = next((candidate for candidate in payloads if candidate.get("custom_id") == expected), None)
                if payload is not None:
                    return StagedControl(key, expected, payload), generation, message_id
        return None

    def _press_source(self, message_id: int | None, user_id: int | None) -> InteractionHarness:
        actor = self._user_id if user_id is None else user_id
        return InteractionHarness(
            user_id=actor,
            client=self._client,
            message_id=self.interaction.message_harness.id if message_id is None else message_id,
            ephemeral=bool(self.delivery.ephemeral),
        )

    def _selected_button(self, selector: Selector[Any] | str) -> tuple[str, int | None, int | None]:
        button = self.query(selector).one().node
        if not isinstance(button, discord.ui.Button | OverflowItem):
            message = f"selector {selector!r} did not match a button"
            raise TypeError(message)
        if button.disabled:
            message = f"selected button {button.label!r} is disabled"
            raise ValueError(message)
        for view, live_generation, message_id in self._views():
            if view is button.view:
                for key in self.root.snapshot().handler_keys:
                    for generation in (live_generation, None):
                        if control_id(self.root.id, generation, key) == button.custom_id:
                            return key, generation, message_id
        message = f"selected button {button.label!r} has no staged action"
        raise ValueError(message)

    @overload
    async def press(self, key: str | StagedControl, *, user_id: int | None = None) -> InteractionHarness: ...

    @overload
    async def press(self, *, selector: Selector[Any] | str, user_id: int | None = None) -> InteractionHarness: ...

    @overload
    async def press(
        self, key: str | StagedControl, *, expect: Literal["form"], user_id: int | None = None
    ) -> StagedForm: ...

    @overload
    async def press(
        self, *, selector: Selector[Any] | str, expect: Literal["form"], user_id: int | None = None
    ) -> StagedForm: ...

    async def press(
        self,
        key: str | StagedControl | None = None,
        *,
        selector: Selector[Any] | str | None = None,
        user_id: int | None = None,
        expect: Literal["form"] | None = None,
    ) -> InteractionHarness | StagedForm:
        """Press by semantic key, captured control, or selector matching one delivered button.

        A captured control must still have its original rendered ID.
        Pass expect="form" to require exactly one modal and return it for submission.
        """
        if key is not None and selector is None:
            control, generation, message_id = self._located(key)
            if control.payload.get("type") not in (discord.ComponentType.button.value, OverflowItem.COMPONENT_TYPE):
                message = f"control {control.key!r} is not a button"
                raise TypeError(message)
            if control.payload.get("disabled"):
                message = f"control {control.key!r} is disabled"
                raise ValueError(message)
            key = control.key
        elif selector is not None and key is None:
            key, generation, message_id = self._selected_button(selector)
        else:
            message = "Specify exactly one of key or selector"
            raise TypeError(message)
        interaction = self._press_source(message_id, user_id)
        await self.root.dispatch(key, cast(discord.Interaction, interaction.source), generation=generation)
        self.assert_within_limits()
        return interaction if expect is None else self._opened_form(key, interaction)

    def _opened_form(self, key: str, interaction: InteractionHarness) -> StagedForm:
        records = interaction.modals
        if len(records) != 1 or not records[0].args or not isinstance(records[0].args[0], discord.ui.Modal):
            message = f"control {key!r} did not open exactly one modal"
            raise AssertionError(message)
        return StagedForm(
            records[0].args[0],
            client=self._client,
            user_id=interaction.user.id,
            message_id=interaction.message_harness.id,
            ephemeral=interaction.message_harness.flags.ephemeral,
            check=self.assert_within_limits,
        )

    @overload
    async def select(
        self, key: str | StagedControl, values: Sequence[str] | Sequence[EntityRef], *, user_id: int | None = None
    ) -> InteractionHarness: ...

    @overload
    async def select(
        self,
        key: str | StagedControl,
        values: Sequence[str] | Sequence[EntityRef],
        *,
        expect: Literal["form"],
        user_id: int | None = None,
    ) -> StagedForm: ...

    async def select(
        self,
        key: str | StagedControl,
        values: Sequence[str] | Sequence[EntityRef],
        *,
        user_id: int | None = None,
        expect: Literal["form"] | None = None,
    ) -> InteractionHarness | StagedForm:
        """Submit option keys or native entity references through the delivered control.

        Entity references use integer Discord IDs. Staging supplies no resolved guild objects.
        Pass expect="form" to require exactly one modal and return it for submission.
        """
        control, generation, message_id = self._located(key)
        selection: list[str] | _EntityValues
        match control.payload.get("type"):
            case 3:
                if isinstance(values, str) or not all(isinstance(value, str) for value in values):
                    message = f"control {control.key!r} requires a sequence of option keys"
                    raise TypeError(message)
                selection = list(cast(Sequence[str], values))
            case 5 | 6 | 7 | 8:
                if not all(isinstance(value, EntityRef) for value in values):
                    message = f"control {control.key!r} requires EntityRef values"
                    raise TypeError(message)
                selection = _EntityValues(tuple(cast(Sequence[EntityRef], values)), ())
            case _:
                message = f"control {control.key!r} is not a select"
                raise TypeError(message)
        live = self.root._presenter.publication.control(control.key)
        if control.payload.get("disabled") or not _accepts_input(live, selection):
            message = f"control {control.key!r} does not accept this selection"
            raise ValueError(message)
        interaction = self._press_source(message_id, user_id)
        await self.root.dispatch(
            control.key,
            cast(discord.Interaction, interaction.source),
            selection,
            generation=generation,
        )
        self.assert_within_limits()
        return interaction if expect is None else self._opened_form(control.key, interaction)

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
    ``await ui.press("save")`` and inspect ``ui.texts()``. Exit closes the runtime and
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
