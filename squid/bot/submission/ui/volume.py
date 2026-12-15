"""Review a Door Rules measurement before replacing size answers."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, override

import squid_ui as ui
from squid.core.builds.domain.volume import WiringVolume
from squid.core.i18n import tr
from squid_ui.ext.discord import PressEvent, Request, ResponseSpec, Screen, ScreenNode

if TYPE_CHECKING:
    from squid.bot.submission.ui.sections import AnswerWorkspace


class VolumeScreen(Screen[None]):
    policy = ResponseSpec(audience="personal", timeout=600)
    readings: Mapping[str, str] = ui.state({})

    def __init__(self, workspace: AnswerWorkspace) -> None:
        self.workspace = workspace
        self.revision = workspace.revision

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        if self.outcome is not None:
            return (ui.note(tr(t"volume-done = Check the dimensions in the editor.")),)
        nodes: list[ScreenNode] = [
            ui.heading(tr(t"volume-title = Measure cumulative volume")),
            ui.paragraph(
                tr(
                    t"volume-guide = Enter opposite block corners in one coordinate system, one box per line. For example, 0 0 0 4 2 1 spans 5 x 3 x 2 blocks."
                )
            ),
            ui.paragraph(
                tr(
                    t"volume-rules = Exclude the frame and input. Omit door and surface blocks unless needed for the open hallway. Measure wiring outside the passage during both movements. Count contents inside it only while open."
                )
            ),
            ui.note(
                tr(
                    t"volume-hitboxes = For entities, enter only required protrusions. Omit floating parts where a block could be placed."
                )
            ),
        ]
        if self.readings:
            result = WiringVolume.from_cycle(self.readings)
            dimensions = f"{result.width} x {result.height} x {result.depth}"
            volume = result.volume
            nodes.append(ui.paragraph(tr(t"volume-result = {dimensions} · {volume} cubic blocks")))
            nodes.append(
                ui.note(
                    tr(
                        t"volume-replace = Applying replaces dimensions and reported volume. Fractional spans show as approximate whole blocks."
                    )
                )
            )
        fields = (
            ("open", tr(t"volume-open = Open wiring")),
            ("closed", tr(t"volume-closed = Closed wiring")),
            ("motion", tr(t"volume-motion = Wiring during both movements")),
            ("open_hallway", tr(t"volume-hallway = Hallway contents while open")),
            ("entities", tr(t"volume-entities = Required entity bounds in decimal XYZ")),
        )
        title = tr(t"volume-measure = Enter bounds")
        form = ui.forms.FormSpec[Request](
            title,
            tuple(
                ui.forms.TextAreaField[Any](
                    key=key,
                    label=label,
                    placeholder="0 0 0 4 2 1",
                    maximum=1000,
                    required=key in {"open", "closed", "motion"},
                    default=self.readings.get(key),
                )
                for key, label in fields
            ),
            validator=self._validate,
        )
        nodes.append(
            ui.action_row(
                bool(self.readings)
                and ui.action(tr(t"volume-apply = Apply measurement"), self._apply, key="apply", tone=ui.Tone.SUCCESS),
                ui.form_trigger(title, form, key="measure", on_submit=self._measure),
                ui.action(tr(t"bot-submission-ui-views-cancel = Cancel"), self._cancel, key="cancel"),
            )
        )
        return tuple(nodes)

    @staticmethod
    def _validate(values: Mapping[str, object]) -> tuple[ui.forms.FormError, ...]:
        try:
            WiringVolume.from_cycle(values)
        except ValueError:
            return (
                ui.forms.FormError(
                    tr(
                        t"volume-invalid = Enter six coordinates per line. Only entity bounds can use decimals and must span all three axes."
                    )
                ),
            )
        return ()

    async def _measure(self, event: ui.SubmitEvent[Request]) -> None:
        self.readings = {key: str(value) for key, value in event.values.items() if value}

    async def _apply(self, event: PressEvent) -> None:
        result = WiringVolume.from_cycle(self.readings)
        await self.workspace.save_values(event.transaction, result.answers(), base_revision=self.revision)
        self.complete(event, None)

    async def _cancel(self, event: PressEvent) -> None:
        self.complete(event, None)
