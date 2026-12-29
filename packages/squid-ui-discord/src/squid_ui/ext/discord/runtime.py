"""Install and locate the Discord UI services owned by one client.

Installation assembles sessions, challenge handling, an execution host, and optional
scheduling without starting tasks. Enter runtime.running() to start those services and
close them before the client disconnects.

Commands and component callbacks recover those same services through DiscordUIRuntime.of,
using their interaction or other client-bearing source. A Scope groups the message roots
opened by one application owner, so unloading a cog can finish its live panels together."""

import logging
import re
import weakref
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any, Never, Self, Unpack, cast, overload, override

import anyio
from anyio.abc import TaskStatus

import discord
from discord.ext import commands
from squid_ui.content.text import plain
from squid_ui.ext.discord import live
from squid_ui.ext.discord.access import AccessPolicy
from squid_ui.ext.discord.acknowledgement import seconds_to_respond, watch_acknowledgement
from squid_ui.ext.discord.challenges import ChallengeRunner, DialogPresenter
from squid_ui.ext.discord.config import Config
from squid_ui.ext.discord.contracts import LocalizationResolver
from squid_ui.ext.discord.delivery import DeliveryResult, Replyable
from squid_ui.ext.discord.facade import Scope
from squid_ui.ext.discord.lifetime import CloseReason, DiscordUIRuntimeMissing, Lifetime
from squid_ui.ext.discord.messages.contracts import MessageRootBehaviorOptions
from squid_ui.ext.discord.messages.defaults import MessageRootDefaults
from squid_ui.ext.discord.messages.presenter import _acknowledge
from squid_ui.ext.discord.messages.root import MessageRoot
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.messages.wiring import _MOUNTED_DISPATCH
from squid_ui.ext.discord.native_items import discord_py_finds
from squid_ui.ext.discord.request import Request, request
from squid_ui.ext.discord.response import Presented, ResponseSpec, Sent
from squid_ui.ext.discord.routing import RouteComponent, routers
from squid_ui.ext.discord.sessions import SessionManager
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.factories import paragraph
from squid_ui.profiling import NoOpProfiler, OperationKind, TraceResult, TraceStatus
from squid_ui.routing import CONTROL_PREFIX, IN_PLACE_PREFIX, InvalidAddress, MountedRouter
from squid_ui.runtime.definition import Component
from squid_ui.runtime.services import UIExecutionHost

type RuntimeSource = discord.Client | discord.Interaction[Any] | Replyable | discord.Message
"""Anything an installation can be found from: the client, or something carrying one."""


_CONTROL_ID = re.compile(r"ctl:(?P<root>[A-Za-z0-9_-]{8}):(?P<generation>[0-9]+|-):(?P<key>.+)")


class DiscordUIRuntime[ClientT: discord.Client]:
    """The Discord runtime installed on one client; `close()` ends it.

    Use install to assemble shared services and defaults, then enter running() to supervise their
    tasks. Requests use of to find this same runtime
    from their source, and scope to associate live panels with an application owner.
    Closing the runtime finishes its scopes and sessions before unregistering it.

    Installation also resolves a construction dependency: the dialog presenter needs
    the session manager and challenge runner, while new sessions need that presenter.
    """

    def __init__(
        self,
        client: ClientT,
        *,
        sessions: SessionManager,
        challenges: ChallengeRunner,
        scheduler: MessageRootScheduler | None,
        localization: LocalizationResolver | None,
        response_defaults: ResponseSpec,
        config: Config,
        routes: MountedRouter[Request[Any, ClientT], ResponseSpec] | None = None,
    ) -> None:
        self._client = client
        self.sessions = sessions
        self.challenges = challenges
        self.scheduler = scheduler
        self.localization = localization
        self.response_defaults = response_defaults
        self.config = config
        self.routes = routes
        self.execution_host = sessions.defaults.execution_host
        self._lifetime = Lifetime()
        self._lifetime.adopt(sessions._lifetime)

    @property
    def client(self) -> ClientT:
        """The client this runtime was installed on."""
        return self._client

    @property
    def defaults(self) -> MessageRootDefaults:
        """The session manager's current mount defaults, shared rather than copied."""
        return self.sessions.defaults

    @defaults.setter
    def defaults(self, defaults: MessageRootDefaults) -> None:
        self.sessions.defaults = defaults

    def seconds_to_respond(self, interaction: discord.Interaction[Any]) -> float:
        """Seconds left to start a first response, after allowing for `discord_latency`."""
        return seconds_to_respond(interaction, self.defaults.discord_latency)

    def mount(
        self,
        component: Component[ComponentsV2Target, Request[Any, ClientT]],
        *,
        access: AccessPolicy,
        **overrides: Unpack[MessageRootBehaviorOptions],
    ) -> MessageRoot:
        """Construct a mount from this host's defaults, applying per-call overrides.

        The reason a panel needs no object but the host: chrome, localization, the error
        hook and the challenge presenter all arrive with it.
        """
        root = self.defaults.mount(component, access=access, **overrides)
        root._lifetime.mount_manager = weakref.ref(self.sessions)
        return root

    @staticmethod
    async def dispatch_unmatched_control(interaction: discord.Interaction) -> None:
        """Dispatch a click that discord.py could not match. Call this from ``on_interaction``.

        A mounted control goes unmatched when its view was replaced first. The click goes to
        its live root, which judges it by the generation it was drawn in. When that root has
        finished or cannot identify the control, the click is only acknowledged, so Discord
        does not report it as failed.

        A routed control goes unmatched when it sits inside a component discord.py does not
        know, such as a collapsible.
        """
        if interaction.type is not discord.InteractionType.component or _MOUNTED_DISPATCH in interaction.extras:
            return
        data = interaction.data
        custom_id = data.get("custom_id") if data else None
        if not isinstance(custom_id, str):
            return
        if (control := _CONTROL_ID.fullmatch(custom_id)) is not None:
            root = live.find(control["root"])
            generation = None if control["generation"] == "-" else int(control["generation"])
            if root is not None and await root.dispatch_unmatched(interaction, generation, control["key"]):
                return
            try:
                await _acknowledge(interaction)
            except discord.NotFound as error:
                if error.code != 10062:  # Discord already expired the click.
                    raise
            return
        payload = cast(dict[str, Any], data)
        component_type = payload.get("component_type", 0)
        if interaction.message is None or discord_py_finds(interaction.message, component_type, custom_id):
            return
        runtime = Lifetime.installations.get(interaction.client)
        if (
            runtime is not None
            and runtime.routes is not None
            and custom_id.startswith((CONTROL_PREFIX, IN_PLACE_PREFIX))
        ):
            await AddressControl(discord.ui.Button(custom_id=custom_id)).callback(interaction)
            return
        select = component_type == discord.ComponentType.select.value
        component = RouteComponent.SELECT if select else RouteComponent.BUTTON
        for router in routers(interaction.client):
            if router.owns(custom_id, component=component):
                values = tuple(payload.get("values", ()))
                await router.dispatch(interaction, custom_id, component=component, values=values)
                return

    @asynccontextmanager
    async def running(self) -> AsyncGenerator[None]:
        """Start the runtime and close it on exit. Enter inside the client context."""
        # Caller cancellation must reach the execution host only after it
        # has accepted cleanup for every mounted panel.
        services = anyio.CancelScope(shield=True)

        async def run_services(*, task_status: TaskStatus[None]) -> None:
            with services:
                await self.run(task_status=task_status)

        async with anyio.create_task_group() as tasks:
            try:
                await tasks.start(run_services)
                yield
            finally:
                try:
                    with anyio.CancelScope(shield=True):
                        await self.close()
                finally:
                    services.cancel()

    async def run(self, *, task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED) -> None:
        """Run the scheduler, challenges, and execution host until the caller cancels.

        Use ``await tasks.start(runtime.run)`` to wait until services can be mounted.
        Applications that track each job's health can start ``scheduler.run()``,
        ``challenges.run()``, and ``execution_host.run()`` separately instead.
        """
        async with anyio.create_task_group() as tasks:
            if self.scheduler is not None:
                tasks.start_soon(self.scheduler.run)
            tasks.start_soon(self.challenges.run)
            if self.execution_host is not None:
                await tasks.start(self.execution_host.run)
            task_status.started()

    async def close(self) -> None:
        """Finish the sessions, close the execution host, and unregister this runtime.

        The application's task group still owns ``run()``. Cancel it there when the
        application is ready to stop the scheduler and challenge runner too.
        """
        roots = self._lifetime.start_close()
        try:
            await Lifetime.finish_roots(roots, reason=CloseReason.SHUTDOWN)
        finally:
            try:
                if self.execution_host is not None:
                    with anyio.CancelScope(shield=True):
                        await self.execution_host.close()
            finally:
                if Lifetime.installations.get(self.client) is self:
                    if self.routes is not None:
                        self.client.remove_dynamic_items(AddressControl)
                    del Lifetime.installations[self.client]

    @classmethod
    @overload
    def of[SourceClientT: discord.Client](
        cls, source: SourceClientT | discord.Interaction[SourceClientT]
    ) -> DiscordUIRuntime[SourceClientT]: ...

    @classmethod
    @overload
    def of[BotT: commands.Bot](cls, source: commands.Context[BotT]) -> DiscordUIRuntime[BotT]: ...

    @classmethod
    @overload
    def of(cls, source: Replyable | discord.Message) -> DiscordUIRuntime[Any]: ...

    @classmethod
    def of(cls, source: RuntimeSource) -> DiscordUIRuntime[Any]:
        """The host installed on the client `source` names.

        Raises:
            DiscordUIRuntimeMissing: Nothing was installed on it.
        """
        return Lifetime.runtime_for(source)

    def _live_scope[OwnerT](self, owner: OwnerT) -> Scope[OwnerT, ClientT] | None:
        for node in self._lifetime.children:
            scope = node.scope
            if scope is not None and scope.owner is owner and not scope.closed:
                return cast(Scope[OwnerT, ClientT], scope)
        return None

    @overload
    def scope(self, owner: None) -> Never: ...

    @overload
    def scope[OwnerT](self, owner: OwnerT) -> Scope[OwnerT, ClientT]: ...

    def scope[OwnerT](self, owner: OwnerT | None) -> Scope[OwnerT, ClientT]:
        """Return the scope for this exact owner, registering one if needed."""
        if owner is None:
            message = "None cannot own a Discord UI scope"
            raise TypeError(message)
        if (existing := self._live_scope(owner)) is not None:
            return existing
        scope = Scope(self, owner)
        self._lifetime.adopt(scope._lifetime)
        return scope

    @property
    def app(self) -> Scope[ClientT, ClientT]:
        """The scope owned by the client itself, where unowned requests land."""
        return self.scope(self.client)

    def scope_for[OwnerT](self, owner: OwnerT) -> Scope[OwnerT, ClientT]:
        """Return an owner's registered live scope, raising if it is missing or closed."""
        if (existing := self._live_scope(owner)) is not None:
            return existing
        message = f"{type(owner).__name__} has no live UI scope; register it before dispatch"
        raise RuntimeError(message)

    def scope_of_root(self, root: MessageRoot | None) -> Scope[Any, ClientT]:
        """Find invocation authority through the presentation's lifetime owner."""
        if root is not None:
            if root.finished:
                message = "the component request belongs to a finished message root"
                raise RuntimeError(message)
            root._lifetime.check_manager(self.sessions)
            scope = root._lifetime.scope_owner()
            if scope is not None:
                if scope.runtime is not self:
                    message = "the component belongs to a different Discord runtime"
                    raise ValueError(message)
                return cast(Scope[Any, ClientT], scope)
        return self.app

    async def handle_request_error(self, req: Request[Any, Any], error: Exception, source: str) -> None:
        """Present and observe a callback failure through the installed error policy."""
        policy = self.config.errors
        if policy.render is None and policy.observe is None:
            logging.getLogger(__name__).error("unhandled component error in %s", source, exc_info=error)
            return
        delivery: DeliveryResult | None = None
        try:
            expired = isinstance(error, discord.HTTPException) and error.code == 10062
            if policy.render is not None and not expired:
                content = policy.render(req, error)
                audience = req.audience if req.deferred is not None else "personal"
                result = await req.respond(content, audience=audience or "personal")
                if isinstance(result, Sent | Presented):
                    delivery = result.delivery
        finally:
            if policy.observe is not None:
                await policy.observe(req, error, delivery, source)


def install[ClientT: discord.Client](
    client: ClientT,
    config: Config | None = None,
    *,
    routes: MountedRouter[Request[Any, ClientT], ResponseSpec] | None = None,
) -> DiscordUIRuntime[ClientT]:
    """Assemble and register the UI runtime for a client without starting its tasks.

    The scheduler delivers live reactive updates with or without a topic bus.
    External dependencies carry their owning bus in topic handles. The localization
    callback resolves the locale for each new Request.

    Raises:
        ValueError: A runtime is already installed on the client.
    """
    selected = config or Config()
    defaults = selected.defaults
    if defaults.execution_host is None:
        defaults = defaults.replace(execution_host=UIExecutionHost())
    bus = selected.bus
    profiler = selected.profiler
    localization = selected.localization
    if Lifetime.installations.get(client) is not None:
        message = "client already has a layout host installed"
        raise ValueError(message)
    scheduler = MessageRootScheduler(bus, profiler=profiler)
    defaults = defaults.replace(scheduler=scheduler)
    # Screens without live updates drop the scheduler but still need dispatch traces.
    if defaults.profiler is None and profiler is not None:
        defaults = defaults.replace(profiler=profiler)
    sessions = SessionManager(defaults=defaults)
    challenges = ChallengeRunner()
    # The knot install exists to tie: the presenter needs the registry and the runner, and
    # the registry needs the presenter to hand every mount it opens.
    sessions.defaults = sessions.defaults.replace(challenge=DialogPresenter(sessions, challenges))
    runtime = DiscordUIRuntime(
        client,
        sessions=sessions,
        challenges=challenges,
        scheduler=scheduler,
        localization=localization,
        response_defaults=selected.responses,
        config=selected,
        routes=routes,
    )
    if routes is not None:
        client.add_dynamic_items(AddressControl)
    Lifetime.installations[client] = runtime
    return runtime


_NOOP_PROFILER = NoOpProfiler()


class AddressControl(discord.ui.DynamicItem[discord.ui.Item[Any]], template=r"ui[:>].*"):
    @classmethod
    @override
    async def from_custom_id(
        cls, interaction: discord.Interaction[Any], item: discord.ui.Item[Any], match: re.Match[str], /
    ) -> Self:
        return cls(item)

    @override
    async def callback(self, interaction: discord.Interaction[Any]) -> None:
        context = await request(interaction)
        runtime = context.runtime
        router = runtime.routes
        assert router is not None
        if self.custom_id.startswith(IN_PLACE_PREFIX):
            context._take_over_pressed()
        try:
            match = router.resolve(self.custom_id.removeprefix(CONTROL_PREFIX).removeprefix(IN_PLACE_PREFIX))
        except InvalidAddress:
            await context.respond(paragraph(plain("This control is no longer available.")), audience="personal")
            return
        profiler = runtime.config.profiler or _NOOP_PROFILER
        with profiler.operation(OperationKind.ROUTE_DISPATCH, name=match.endpoint.path) as profile:
            try:
                async with watch_acknowledgement(interaction, latency=runtime.defaults.discord_latency):
                    await router.dispatch(context, match)
            except Exception as error:
                profile.set_result(TraceResult(TraceStatus.FAILED, type(error).__qualname__))
                await runtime.handle_request_error(context, error, f"ui:{match.endpoint.path}")
            else:
                profile.set_result(TraceResult(TraceStatus.COMPLETED))


__all__ = ["DiscordUIRuntime", "DiscordUIRuntimeMissing", "LocalizationResolver", "RuntimeSource", "install"]
