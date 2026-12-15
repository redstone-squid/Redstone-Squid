"""Turn Squid plans into Slack Block Kit messages, modals, and App Home views.

Choose a target for the intended surface, plan the document with squid_ui.planning,
then pass the resulting scene to its renderer. MessageRenderer returns a MessagePayload;
ModalRenderer and HomeRenderer return Slack SDK View objects. The application sends
those values and dispatches incoming action IDs using the matching plan's bindings.
"""

from squid_ui.ext.slack import adapter, renderer, target
from squid_ui.ext.slack.adapter import (
    SLACK_SDK_343_ADAPTER,
    SLACK_SDK_BEHAVIOR_CAPABILITIES,
    slack_sdk_adapter_profile,
)
from squid_ui.ext.slack.protocol import (
    SLACK_COMPONENT_LIMITS,
    SLACK_HOME_DIALECT,
    SLACK_HOME_LIMITS,
    SLACK_MESSAGE_DIALECT,
    SLACK_MESSAGE_LIMITS,
    SLACK_MODAL_DIALECT,
    SLACK_MODAL_LIMITS,
    SlackComponentLimits,
    SlackHomeDialect,
    SlackHomeLimits,
    SlackLimits,
    SlackMessageDialect,
    SlackMessageLimits,
    SlackModalDialect,
    SlackModalLimits,
    home_target,
    message_target,
    modal_target,
)
from squid_ui.ext.slack.renderer import AssetResolver, HomeRenderer, MessagePayload, MessageRenderer, ModalRenderer
from squid_ui.ext.slack.target import (
    SLACK_HOME_SDK343,
    SLACK_MESSAGE_SDK343,
    SLACK_MODAL_SDK343,
    home,
    message,
    modal,
)
from squid_ui.ext.slack.target_types import (
    SlackAdapter,
    SlackHomeTarget,
    SlackMessageTarget,
    SlackModalTarget,
    SlackSdk343Adapter,
    SlackSdkAdapter,
    SlackTarget,
)

__all__ = [
    "SLACK_COMPONENT_LIMITS",
    "SLACK_HOME_DIALECT",
    "SLACK_HOME_LIMITS",
    "SLACK_HOME_SDK343",
    "SLACK_MESSAGE_DIALECT",
    "SLACK_MESSAGE_LIMITS",
    "SLACK_MESSAGE_SDK343",
    "SLACK_MODAL_DIALECT",
    "SLACK_MODAL_LIMITS",
    "SLACK_MODAL_SDK343",
    "SLACK_SDK_343_ADAPTER",
    "SLACK_SDK_BEHAVIOR_CAPABILITIES",
    "AssetResolver",
    "HomeRenderer",
    "MessagePayload",
    "MessageRenderer",
    "ModalRenderer",
    "SlackAdapter",
    "SlackComponentLimits",
    "SlackHomeDialect",
    "SlackHomeLimits",
    "SlackHomeTarget",
    "SlackLimits",
    "SlackMessageDialect",
    "SlackMessageLimits",
    "SlackMessageTarget",
    "SlackModalDialect",
    "SlackModalLimits",
    "SlackModalTarget",
    "SlackSdk343Adapter",
    "SlackSdkAdapter",
    "SlackTarget",
    "adapter",
    "home",
    "home_target",
    "message",
    "message_target",
    "modal",
    "modal_target",
    "renderer",
    "slack_sdk_adapter_profile",
    "target",
]
