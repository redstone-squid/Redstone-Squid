"""Discord's composition dialects and the protocol targets built from them."""

from squid_ui.authoring.semantic import DocumentLike
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.capabilities import DiscordCapability
from squid_ui.ext.discord.limits import CLASSIC_LIMITS, LIMITS, ClassicLimits, V2Limits
from squid_ui.ext.discord.planning.composition.classic import ClassicCompositionRules
from squid_ui.ext.discord.planning.composition.v2 import V2CompositionRules
from squid_ui.ext.discord.planning.input import ClassicInput, V2Input
from squid_ui.ext.discord.target_types import ClassicTarget, ComponentsV2Target, DiscordAdapter
from squid_ui.planning.pagination.navigation import NavFactory
from squid_ui.planning.target import AdapterProfile, InputPolicy, Target
from squid_ui.target_types import Capability


class ClassicDialect:
    """Pre-Components-V2 message shape. Everything else about planning is shared."""

    id = "discord.components-v1"
    version = 1
    capabilities = frozenset(
        {
            Capability.ACTIONS_BUTTONS,
            DiscordCapability.ACTIONS_PREMIUM,
            Capability.ACTIONS_SELECT,
            Capability.ACTIONS_ENTITY,
            Capability.FORMS_MODAL,
            DiscordCapability.FORMS_CHECKBOX_GROUP,
            DiscordCapability.LAYOUT_EMBED,
            DiscordCapability.LAYOUT_EMBED_FIELDS,
            DiscordCapability.MESSAGE_CONTENT,
        }
    )
    render_target = ClassicTarget
    body_type = scene.ClassicMessage
    default_limits = CLASSIC_LIMITS
    # A classic message has no component that can hold a native discord.py item.
    realizes_extensions = False

    @property
    def navigation(self) -> NavFactory | None:
        return None

    def input_policy(self, limits: ClassicLimits) -> InputPolicy:
        return InputPolicy(
            max(limits.content, limits.embeds.description),
            native=ClassicInput,
            select_options_per_page=limits.components.select_options,
        )

    def rules[R](self, document: DocumentLike[R], limits: ClassicLimits) -> ClassicCompositionRules[R]:
        return ClassicCompositionRules[R](limits)


CLASSIC_DIALECT = ClassicDialect()


class V2Dialect:
    """Discord Components V2 shape. Everything else about planning is shared."""

    id = "discord.components-v2"
    version = 1
    capabilities = frozenset(
        {
            Capability.ACTIONS_BUTTONS,
            DiscordCapability.ACTIONS_PREMIUM,
            Capability.ACTIONS_SELECT,
            Capability.ACTIONS_ENTITY,
            DiscordCapability.FORMS_ENTITY,
            DiscordCapability.FORMS_FILE,
            DiscordCapability.FORMS_CHECKBOX_GROUP,
            Capability.FORMS_MODAL,
            Capability.LAYOUT_CONTAINER,
            Capability.LAYOUT_GALLERY,
            Capability.LAYOUT_SECTION,
        }
    )
    render_target = ComponentsV2Target
    body_type = scene.ComponentsV2
    default_limits = LIMITS
    realizes_extensions = True

    @property
    def navigation(self) -> NavFactory | None:
        return None

    def input_policy(self, limits: V2Limits) -> InputPolicy:
        return InputPolicy(
            limits.total_text,
            character_axis=True,
            native=V2Input,
            select_options_per_page=limits.components.select_options,
        )

    def rules[R](self, document: DocumentLike[R], limits: V2Limits) -> V2CompositionRules[R]:
        return V2CompositionRules[R](limits)


V2_DIALECT = V2Dialect()


V2_TARGET_ID = V2_DIALECT.id


CLASSIC_TARGET_ID = CLASSIC_DIALECT.id


V2_PROTOCOL_CAPABILITIES = V2_DIALECT.capabilities


CLASSIC_PROTOCOL_CAPABILITIES = CLASSIC_DIALECT.capabilities


def components_v2_target[AdapterT: DiscordAdapter](
    adapter: AdapterProfile[AdapterT],
    *,
    limits: V2Limits = LIMITS,
) -> Target[V2Limits, scene.ComponentsV2, ComponentsV2Target, AdapterT]:
    """Build a Components V2 protocol target from an adapter's verified behavior."""
    return Target(dialect=V2_DIALECT, adapter=adapter, limits=limits)


def classic_target[AdapterT: DiscordAdapter](
    adapter: AdapterProfile[AdapterT],
    *,
    limits: ClassicLimits = CLASSIC_LIMITS,
) -> Target[ClassicLimits, scene.ClassicMessage, ClassicTarget, AdapterT]:
    """Build a classic-message protocol target from an adapter's verified behavior."""
    return Target(dialect=CLASSIC_DIALECT, adapter=adapter, limits=limits)
