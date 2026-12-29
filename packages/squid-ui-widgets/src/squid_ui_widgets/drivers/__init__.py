"""Connect pure widget transitions to local callbacks or routed control IDs.

A machine describes what to show for a state and what state follows an action. Its driver
supplies the controls that carry actions back: ComponentDriver stores reactive state and
binds callbacks, while RouteDriver asks the host to encode state into each routed control.
For example, the same Tabs machine can switch a live component's selection or describe a
new selected state for a persistent message's route handler.
"""

from squid_ui_widgets.drivers.component import ComponentDriver, MachineComponent
from squid_ui_widgets.drivers.contracts import (
    FormPresentingMachine,
    FormValues,
    MachineControls,
    RouteEncoder,
    StateMachine,
    TransitionEvent,
    TransitionHandler,
    TransitionRoute,
)
from squid_ui_widgets.drivers.routed import RouteDriver
from squid_ui_widgets.drivers.scoped import NestedAction, ScopedDriver

__all__ = [
    "ComponentDriver",
    "FormPresentingMachine",
    "FormValues",
    "MachineComponent",
    "MachineControls",
    "NestedAction",
    "RouteDriver",
    "RouteEncoder",
    "ScopedDriver",
    "StateMachine",
    "TransitionEvent",
    "TransitionHandler",
    "TransitionRoute",
]
