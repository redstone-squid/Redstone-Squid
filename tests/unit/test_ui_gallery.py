"""The UI gallery plugin still sees renders through the message-root hook it relies on."""

import json
from pathlib import Path
from typing import override

import squid_ui as sl
import squid_ui.ext.discord as sd
from tests.support.ui_gallery import GalleryRecorder


async def _ignore(_event: object) -> None: ...


class _Sample(sd.Screen):
    alerts: bool = sl.state(False)

    async def _toggle(self, event: sl.ToggleEvent) -> None:
        self.alerts = event.value

    @override
    def render(self) -> sl.LayoutNode:
        async def noop(event: sl.PressEvent) -> None:
            del event

        return sl.section(
            sl.actions(
                sl.action("Save", noop, key="save"),
                sl.action("Cancel", noop, key="cancel"),
                key="actions",
                overflow="menu",
            ),
            sl.toggle("Alerts", key="alerts", on=self.alerts, on_change=self._toggle),
            title=sl.heading("Sample"),
        )


async def test_recorder_captures_each_distinct_render_once(tmp_path: Path) -> None:
    recorder = GalleryRecorder(module_prefix=__name__)
    recorder.current_test = "toggle alerts"
    uninstall = recorder.install()
    try:
        async with sd.testing.stage(_Sample()) as ui:
            await ui.press("alerts")
            await ui.press("alerts")
    finally:
        uninstall()

    # Pressing the toggle changes its label, so the press produces a second distinct scene.
    first, pressed = recorder.renders.values()
    assert (first.screen, pressed.screen) == ("_Sample", "_Sample")
    assert "Alerts: Off" in first.preview
    assert "Alerts: On" in pressed.preview
    assert first.error is None

    recorder.write(tmp_path)

    workflow = (tmp_path / "workflows.html").read_text()
    assert "Press Alerts: Off" in workflow
    assert "Press Alerts: On" in workflow
    assert "toggle alerts" in workflow
    assert workflow.count(f"renders/{first.stem}.html") == 2
    assert workflow.index(pressed.stem) < workflow.rindex(first.stem)
    assert len(json.loads((tmp_path / "index.json").read_text())) == 2
    assert "Alerts: Off" in (tmp_path / "index.html").read_text()
    assert len(list((tmp_path / "renders").glob("*.html"))) == 2


async def test_recorder_ignores_components_outside_the_module_prefix() -> None:
    recorder = GalleryRecorder(module_prefix="squid.")
    uninstall = recorder.install()
    try:
        async with sd.testing.stage(_Sample()):
            pass
    finally:
        uninstall()

    assert recorder.renders == {}


async def test_gallery_records_controls_and_modal_fields_in_order(tmp_path: Path) -> None:
    class Editor(sd.Screen):
        @override
        def render(self) -> sl.LayoutNode:
            return sl.stack(
                sl.choices(
                    *(
                        sl.choice(label, key=label.lower())
                        for label in ("Door", "Utility", "Other", "Extender", "Entrance", "All")
                    ),
                    on_change=_ignore,
                    key="category",
                ),
                sl.form_trigger(
                    "Edit",
                    sl.forms.FormSpec("Dimensions", (sl.forms.TextField(key="width", label="Width"),)),
                    key="edit",
                    on_submit=_ignore,
                ),
            )

    recorder = GalleryRecorder(module_prefix=__name__)
    recorder.current_test = "edit dimensions"
    uninstall = recorder.install()
    try:
        async with sd.testing.stage(Editor()) as ui:
            await ui.select("category", ["door"])
            form = await ui.press("edit", expect="form")
            await form.submit({"width": "12345"})
    finally:
        uninstall()

    recorder.write(tmp_path)
    workflow = (tmp_path / "workflows.html").read_text()
    steps = ["Select Door", "Press Edit", "Form · Dimensions · Width", "Submit form"]
    assert [workflow.index(step) for step in steps] == sorted(workflow.index(step) for step in steps)
    assert "12345" not in workflow
