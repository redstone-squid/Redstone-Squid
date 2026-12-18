"""Present Squid layouts and live components through discord.py.

Static rendering plans a document, converts its scene to a MessagePayload, and leaves
delivery to the caller. A live component instead belongs to a MessageRoot: the frontend
that delivers its message, dispatches interactions, and refreshes the display as state
changes. The message root survives the native views replaced by each render.

Install one DiscordUIRuntime per client to share services and defaults. Its scopes tie
message-root lifetimes to application owners such as cogs, while Request supplies the
reply and acknowledgement context for a particular command or interaction.
"""

from importlib import import_module

# `target.v2()` and `target.classic()` are deliberately not promoted here: `classic` at this
# level already names the classic-composition submodule, and one name may not mean two things.
from squid_ui.ext.discord import (
    access,
    actions,
    adapter,
    adoption,
    challenges,
    classic,
    cog,
    command_tree,
    commands,
    config,
    conformance,
    contracts,
    delivery,
    devtools,
    facade,
    fragments,
    guards,
    inspection,
    live,
    messages,
    navigation,
    primitives,
    rendering,
    response,
    roles,
    routing,
    runtime,
    scene,
    screen,
    screen_commands,
    session_specs,
    sessions,
    target,
    testing,
    v2,
)
from squid_ui.ext.discord import limits as limits
from squid_ui.ext.discord import (
    modal as modals,
)
from squid_ui.ext.discord.access import (
    AccessDecision,
    AccessPolicy,
    Allowed,
    Denied,
    Everyone,
    Outsider,
    OutsiderPress,
    Owner,
    Users,
)
from squid_ui.ext.discord.cog import Cog
from squid_ui.ext.discord.command_tree import CommandTree
from squid_ui.ext.discord.commands import (
    Choice,
    CommandPolicy,
    CommandResult,
    Group,
    HybridGroup,
    Option,
    PendingCard,
    autocomplete,
    command,
    context_menu,
    hybrid_command,
    hybrid_group,
    prefix_command,
)
from squid_ui.ext.discord.config import Config, ErrorPolicy
from squid_ui.ext.discord.conformance import conform
from squid_ui.ext.discord.contracts import Audience, Private
from squid_ui.ext.discord.events import (
    ActionEvent,
    ChoiceEvent,
    EntityEvent,
    EntitySelectionEvent,
    InvalidSubmitEvent,
    NavigateEvent,
    OpenEvent,
    PressEvent,
    ScaleEvent,
    SelectionEvent,
    SubmitEvent,
    ToggleEvent,
    on_choice,
    on_entity,
    on_entity_selection,
    on_invalid_submit,
    on_navigate,
    on_press,
    on_scale,
    on_selection,
    on_submit,
    on_toggle,
)
from squid_ui.ext.discord.facade import Scope
from squid_ui.ext.discord.fragments import contribute
from squid_ui.ext.discord.lifetime import CloseReason
from squid_ui.ext.discord.messages.contracts import MessageRootConfig, PauseUpdates, RenewEphemeral
from squid_ui.ext.discord.messages.defaults import MessageRootDefaults
from squid_ui.ext.discord.messages.payload import (
    MessageMode,
    MessageModeError,
    MessagePayload,
    message_mode,
)
from squid_ui.ext.discord.messages.root import (
    MessageRoot,
)
from squid_ui.ext.discord.navigation import StackNavigator
from squid_ui.ext.discord.request import Deferral, Request, RequestOrigin, request
from squid_ui.ext.discord.response import (
    Abandoned,
    Presented,
    Rejected,
    Response,
    ResponseResult,
    ResponseSpec,
    Sent,
    invoker_only,
)
from squid_ui.ext.discord.runtime import (
    DiscordUIRuntime,
    DiscordUIRuntimeMissing,
    install,
)
from squid_ui.ext.discord.screen import (
    Cancelled,
    Completed,
    Screen,
    ScreenCancelReason,
    ScreenNode,
    ScreenResultEvent,
    endpoint_response_spec,
)
from squid_ui.ext.discord.screen_commands import CommandInput, CommandTarget, ScreenCommand, TakesCommandInput
from squid_ui.ext.discord.session_specs import OpenContext, ScopeKind, SessionSpec
from squid_ui.ext.discord.sessions import (
    AdmissionSpec,
    Reject,
    SessionKey,
    SessionManager,
)
from squid_ui.ext.discord.target import (
    DISCORD_V1_DPY27,
    DISCORD_V2_DPY27,
)

_LAZY_NAMESPACES = frozenset({"durability"})
# Durability depends on the optional squid-storage package.


def __getattr__(name: str) -> object:
    if name in _LAZY_NAMESPACES:
        module = import_module(f"squid_ui.ext.discord.{name}")
        globals()[name] = module  # bind it, so this hook runs at most once per name
        return module
    raise AttributeError(name)


def __dir__() -> list[str]:
    return sorted(set(globals()) | _LAZY_NAMESPACES)


__all__ = [
    "DISCORD_V1_DPY27",
    "DISCORD_V2_DPY27",
    "Abandoned",
    "AccessDecision",
    "AccessPolicy",
    "ActionEvent",
    "AdmissionSpec",
    "Allowed",
    "Audience",
    "Cancelled",
    "Choice",
    "ChoiceEvent",
    "ClassicTarget",
    "CloseReason",
    "Cog",
    "CommandInput",
    "CommandPolicy",
    "CommandResult",
    "CommandTarget",
    "CommandTree",
    "Completed",
    "ComponentsV2Target",
    "Config",
    "Deferral",
    "Denied",
    "DiscordUIRuntime",
    "DiscordUIRuntimeMissing",
    "EntityEvent",
    "EntitySelectionEvent",
    "ErrorPolicy",
    "Everyone",
    "Group",
    "HybridGroup",
    "InvalidSubmitEvent",
    "MessageMode",
    "MessageModeError",
    "MessagePayload",
    "MessageRoot",
    "MessageRootConfig",
    "MessageRootDefaults",
    "NavigateEvent",
    "OpenContext",
    "OpenEvent",
    "Option",
    "Outsider",
    "OutsiderPress",
    "Owner",
    "PauseUpdates",
    "PendingCard",
    "Presented",
    "PressEvent",
    "Private",
    "Reject",
    "Rejected",
    "RenewEphemeral",
    "Request",
    "RequestOrigin",
    "Response",
    "ResponseResult",
    "ResponseSpec",
    "ScaleEvent",
    "Scope",
    "ScopeKind",
    "Screen",
    "ScreenCancelReason",
    "ScreenCommand",
    "ScreenNode",
    "ScreenResultEvent",
    "SelectionEvent",
    "Sent",
    "SessionKey",
    "SessionManager",
    "SessionSpec",
    "StackNavigator",
    "SubmitEvent",
    "TakesCommandInput",
    "ToggleEvent",
    "Users",
    "access",
    "actions",
    "adapter",
    "adoption",
    "autocomplete",
    "challenges",
    "classic",
    "cog",
    "command",
    "command_tree",
    "commands",
    "config",
    "conform",
    "conformance",
    "context_menu",
    "contracts",
    "contribute",
    "delivery",
    "devtools",
    "durability",
    "endpoint_response_spec",
    "facade",
    "fragments",
    "guards",
    "hybrid_command",
    "hybrid_group",
    "inspection",
    "install",
    "invoker_only",
    "limits",
    "live",
    "message_mode",
    "messages",
    "modals",
    "navigation",
    "on_choice",
    "on_entity",
    "on_entity_selection",
    "on_invalid_submit",
    "on_navigate",
    "on_press",
    "on_scale",
    "on_selection",
    "on_submit",
    "on_toggle",
    "prefix_command",
    "primitives",
    "rendering",
    "request",
    "response",
    "roles",
    "routing",
    "runtime",
    "scene",
    "screen",
    "screen_commands",
    "session_specs",
    "sessions",
    "target",
    "testing",
    "v2",
]

from squid_ui.ext.discord.planning import semantics as _native_semantics

_native_semantics.install()

from squid_ui.ext.discord.target_types import ClassicTarget as ClassicTarget
from squid_ui.ext.discord.target_types import ComponentsV2Target as ComponentsV2Target
