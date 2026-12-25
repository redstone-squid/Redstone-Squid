"""Check render-target propagation through widget content and both drivers.

Every ignored line is an assertion that the checker rejects a target mismatch. An unused
suppression means a generic parameter stopped reaching the component or rendered document.
"""

from typing import assert_type, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui.authoring.semantic import DocumentLike
from squid_ui.ext.discord.primitives import Panel, Text
from squid_ui.ext.discord.target import classic, v2
from squid_ui.ext.discord.target_types import ClassicTarget, ComponentsV2Target
from squid_ui.planning import plan
from squid_ui.routing import RouteRef

v2_tab = widgets.Tab("details", "Details", Panel((Text("V2 only"),)))
assert_type(v2_tab, widgets.Tab[ComponentsV2Target])

v2_tabs = widgets.Tabs((v2_tab,), key="tabs")
assert_type(v2_tabs, widgets.Tabs[ComponentsV2Target])

v2_component = v2_tabs
assert_type(v2_component, widgets.Tabs[ComponentsV2Target])
assert_type(v2_component.machine, widgets.machines.Tabs[ComponentsV2Target])

portable_tabs = widgets.Tabs((widgets.Tab("details", "Details", ui.paragraph("portable")),), key="tabs")
assert_type(portable_tabs, widgets.Tabs[ui.RenderTarget])


def accepts_classic(component: ui.Component[ClassicTarget]) -> None:
    del component


accepts_classic(portable_tabs)
accepts_classic(v2_component)  # pyright: ignore[reportArgumentType]  # pyrefly: ignore[bad-argument-type]

routed = widgets.RouteDriver[widgets.TabsState, ComponentsV2Target](lambda route: RouteRef(route.action)).render(
    v2_tabs.machine, v2_tabs.machine_state
)
assert_type(routed, DocumentLike[ComponentsV2Target])
plan(routed, target=v2())
plan(routed, target=classic())  # pyright: ignore[reportArgumentType]  # pyrefly: ignore[no-matching-overload, bad-argument-type]


v2_wizard = widgets.Wizard("Setup", (widgets.WizardStep("details", "Details", Panel((Text("V2 only"),))),))
assert_type(v2_wizard, widgets.Wizard[ComponentsV2Target])
assert_type(v2_wizard.machine, widgets.machines.Wizard[ComponentsV2Target])
accepts_classic(v2_wizard)  # pyrefly: ignore[bad-argument-type]  # pyright: ignore[reportArgumentType]


class NativeContext:
    pass


class NativePanel(ui.Component[ComponentsV2Target, NativeContext]):
    @override
    def render(self) -> DocumentLike[ComponentsV2Target, NativeContext]:
        return ui.paragraph("Native context required")


native_tabs = widgets.Tabs((widgets.Tab("native", "Native", NativePanel()),), key="native")
assert_type(native_tabs, widgets.Tabs[ComponentsV2Target, NativeContext])
assert_type(native_tabs.machine, widgets.machines.Tabs[ComponentsV2Target, NativeContext])
native_wizard = widgets.Wizard("Native", (widgets.WizardStep("native", "Native", NativePanel()),))
assert_type(native_wizard, widgets.Wizard[ComponentsV2Target, NativeContext])
assert_type(native_wizard.machine, widgets.machines.Wizard[ComponentsV2Target, NativeContext])


def accepts_portable_context(component: ui.Component[ComponentsV2Target]) -> None:
    del component


accepts_portable_context(native_tabs)  # pyrefly: ignore[bad-argument-type]  # pyright: ignore[reportArgumentType]
accepts_portable_context(native_wizard)  # pyrefly: ignore[bad-argument-type]  # pyright: ignore[reportArgumentType]
