"""The Discord editor for the other sizes a door can be built at.

The `door_expansion` answer holds the whole `DoorParameterization` document. This screen edits
it in the same layers as the web: a size per opening axis first, then each variant's formulas,
build size, volume and timings, then parameters no axis follows. Source evidence is shown but
never changed, and every save replaces the answer through the workspace, so undo works as for
any other field.
"""

import re
from collections.abc import Mapping
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, cast, get_args, override

from pydantic import ValidationError

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.submission.parse import format_dimensions
from squid.core.builds.application.durations import TimeUnit
from squid.core.builds.domain.expandable_size import (
    OPENING_AXES,
    AdjustableAxis,
    AxisSize,
    FixedAxis,
    FormulaAxis,
    OpeningAxis,
    default_parameter,
    read_axis,
    with_axis,
)
from squid.core.builds.domain.expansion import (
    DoorParameterization,
    ExpansionBranch,
    ExpansionBuildDimensions,
    ExpansionParameter,
    ExpansionTiming,
)
from squid.core.builds.domain.expansion_evaluation import ExpansionReview, NormalizedExpansion, PointStatus
from squid.core.builds.domain.measurements import DoorMeasurements
from squid.core.errors import JSONValue
from squid.core.i18n import tr
from squid_i18n import Text, md_tr
from squid_ui.content.text import md
from squid_ui.ext.discord import PressEvent, ResponseSpec, Screen, ScreenNode, SessionSpec

if TYPE_CHECKING:
    from squid.bot.submission.ui.sections import AnswerWorkspace

FIELD_ID = "door_expansion"

type TimingMethod = Literal[
    "opening", "opening_visible", "closing", "closing_visible", "opening_reset", "closing_reset"
]
type TimingUnit = Literal["game_tick", "redstone_tick", "second", "unknown"]

_AXIS_LABELS = {
    "width": tr(t"expansion-axis-width = Width"),
    "height": tr(t"expansion-axis-height = Height"),
    "depth": tr(t"expansion-axis-depth = Depth"),
}
_UNITS: Mapping[str, TimingUnit] = {"gt": "game_tick", "rt": "redstone_tick", "s": "second"}
_UNIT_SUFFIXES = {unit: suffix for suffix, unit in _UNITS.items()}
_METHODS: tuple[TimingMethod, ...] = get_args(TimingMethod.__value__)
_NO_LIMIT = frozenset({"no limit", "none", "unbounded", "∞", "inf", "infinite"})
_TIMING_LINE = re.compile(r"^\s*([a-z_ ]+?)\s*(?:\(([^)]*)\))?\s*:\s*(.+?)\s*$", re.IGNORECASE)


def read_expansion(value: JSONValue) -> DoorParameterization | None:
    """The answer as a document; an unreadable answer reads as no document."""
    try:
        return DoorParameterization.model_validate(value) if value is not None else None
    except ValidationError:
        return None


def expansion_summary(expansion: DoorParameterization | None) -> Text:
    """The sizes on one line, such as "Width 3 and up · Height 4"."""
    if expansion is None:
        return tr(t"expansion-none = No sizes given yet")
    parts = [Text(t"{_AXIS_LABELS[axis]} {_axis_text(read_axis(expansion, axis))}") for axis in _stated_axes(expansion)]
    if len(expansion.branches) > 1:
        count = len(expansion.branches)
        parts.append(tr(t"expansion-variant-count = {count} variants"))
    return Text.join(" · ", parts) if parts else tr(t"expansion-no-sizes = Source notes only")


def tile_summary(tile: DoorMeasurements) -> Text:
    """One tile on one line, such as "Door size 1 x 3 x 1 · Build size 3 x 5 x 2 · 24 blocks"."""
    parts: list[Text] = []
    for label, dimensions in (
        (tr(t"tile-door-size = Door size"), tile.door_dimensions),
        (tr(t"tile-build-size = Build size"), tile.size.dimensions),
    ):
        if any(side is not None for side in dimensions):
            size = format_dimensions(dimensions)
            parts.append(Text(t"{label} {size}"))
    volume, approximate = tile.size.tile_volume
    if volume is not None:
        blocks = f"{'≈' if approximate else ''}{volume}"
        parts.append(tr(t"tile-volume = {blocks} blocks"))
    unit = TimeUnit.for_timings((tile.normal_opening_time, tile.normal_closing_time))
    for label, ticks, approximate in (
        (tr(t"tile-opening = Opens in"), tile.normal_opening_time, tile.normal_opening_time_approximate),
        (tr(t"tile-closing = Closes in"), tile.normal_closing_time, tile.normal_closing_time_approximate),
    ):
        if ticks is not None:
            prefix = "≈" if approximate else ""
            time = unit.text(ticks)
            parts.append(Text(t"{label} {prefix}{time}"))
    return Text.join(" · ", parts)


def review_lines(ws: AnswerWorkspace, expansion: DoorParameterization) -> list[Text]:
    """The title the facts give, whether they cover the schematic, and formulas Squid can't use."""
    review = NormalizedExpansion.from_source(expansion).review(_sample(ws.answers))
    lines: list[Text] = []
    if title := review.title:
        lines.append(tr(t"expansion-title = Titles show: {title}"))
    if (sample := _sample_text(review)) is not None:
        lines.append(sample)
    for issue in review.diagnostics[:5]:
        place = _path_text(issue.path)
        problem = tr(t"expansion-diagnostic = {place}: Squid can't calculate with this, so it's kept as written.")
        lines.append(Text(t"{ui.Tone.WARNING.status_marker}{problem}"))
    if (hidden := len(review.diagnostics) - 5) > 0:
        lines.append(tr(t"expansion-more-diagnostics = …and {hidden} more"))
    return lines


class ExpansionScreen(Screen[None]):
    """Edit the expansion answer one layer at a time; every change saves at once."""

    policy = ResponseSpec(audience="personal", timeout=600, live_updates=True, session=SessionSpec("expansion"))
    variant: int = ui.state(0)

    def __init__(self, workspace: AnswerWorkspace) -> None:
        self.workspace = workspace

    @property
    def expansion(self) -> DoorParameterization | None:
        return read_expansion(self.workspace.answers.get(FIELD_ID))

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        ws = self.workspace
        if self.outcome is not None:
            return (ui.status(tr(t"editor-detail-closed = Done. You can dismiss this message.")),)
        expansion = self.expansion
        children: list[Any] = [ui.heading(tr(t"expansion-heading = Other sizes"))]
        if ws.notice:
            children.append(ui.status(ws.notice, tone=ui.Tone.WARNING))
        axes = [
            Text(t"{_AXIS_LABELS[axis]}: {_axis_text(read_axis(expansion, axis), editing=True)}")
            for axis in OPENING_AXES
        ]
        children.append(ui.paragraph(Text.join("\n", axes)).truncate())
        if expansion is not None and (lines := review_lines(ws, expansion)):
            children.append(ui.paragraph(Text.join("\n", lines)))
        children.append(
            ui.action_row(
                *(
                    ui.action(_AXIS_LABELS[axis], partial(self._edit_axis, axis), key=f"axis_{axis}")
                    for axis in OPENING_AXES
                )
            )
        )
        if expansion is not None:
            children.extend(self._variant_nodes(expansion))
            children.extend(self._parameter_nodes(expansion))
            if source := expansion.raw_description:
                excerpt = source if len(source) <= 300 else source[:299].rstrip() + "…"
                children.extend(
                    (ui.note(tr(t"expansion-source = From the original post")), ui.quote(ui.plain(excerpt)))
                )
        children.append(
            ui.actions(
                None
                if expansion is None
                else ui.action(
                    tr(t"expansion-clear = Build at one size only"), self._clear, key="clear", tone=ui.Tone.DANGER
                ),
                *ws.history_actions(),
                ui.action(
                    tr(t"draft-editor-done = Done"),
                    sd.on_press(self._done),
                    key="done",
                    emphasis=ui.semantic.Emphasis.STRONG,
                ),
                key="expansion-actions",
                overflow="menu",
            )
        )
        return (ui.section(*children, accent=ui.AccentRole.BRAND),)

    def _variant_nodes(self, expansion: DoorParameterization) -> list[Any]:
        branches = expansion.branches
        index = min(self.variant, max(len(branches) - 1, 0))
        nodes: list[Any] = []
        if len(branches) > 1:
            nodes.append(
                ui.choices(
                    *(
                        ui.choice(_variant_name(branch, number), key=str(number))
                        for number, branch in enumerate(branches)
                    ),
                    selection=(str(index),),
                    key="variant",
                    placeholder=tr(t"expansion-pick-variant = Variant to edit"),
                    on_change=self._pick_variant,
                ).windowed(initial=str(index))
            )
        branch = branches[index] if branches else ExpansionBranch()
        nodes.append(ui.paragraph(_branch_text(branch, index, several=len(branches) > 1)).truncate())
        nodes.append(
            ui.action_row(
                ui.action(tr(t"expansion-formulas = Formulas"), partial(self._edit_formulas, index), key="formulas"),
                ui.action(tr(t"expansion-size = Size and volume"), partial(self._edit_size, index), key="size"),
                ui.action(tr(t"expansion-timings = Timings"), partial(self._edit_timings, index), key="timings"),
                ui.action(tr(t"expansion-add-variant = Add variant"), partial(self._add_variant, index), key="add"),
                None
                if len(branches) < 2
                else ui.action(
                    tr(t"expansion-remove-variant = Remove variant"),
                    partial(self._remove_variant, index),
                    key="remove",
                    tone=ui.Tone.DANGER,
                ),
            )
        )
        return nodes

    def _parameter_nodes(self, expansion: DoorParameterization) -> list[Any]:
        axis_names = {
            size.parameter for axis in OPENING_AXES if isinstance(size := read_axis(expansion, axis), AdjustableAxis)
        }
        others = [parameter for parameter in expansion.parameters if parameter.name not in axis_names]
        nodes: list[Any] = []
        if others:
            lines = [md(t"`{parameter.name}` {_parameter_text(parameter)}") for parameter in others]
            nodes.append(
                ui.paragraph(Text.join("\n", (tr(t"expansion-other-parameters = Other parameters"), *lines))).truncate()
            )
            nodes.append(
                ui.choices(
                    *(ui.choice(parameter.name, key=parameter.name) for parameter in others),
                    key="parameter",
                    placeholder=tr(t"expansion-edit-parameter = Edit a parameter…"),
                    on_change=self._pick_parameter,
                ).windowed()
            )
        nodes.append(
            ui.action_row(
                ui.action(tr(t"expansion-add-parameter = Add parameter"), self._add_parameter, key="add_parameter")
            )
        )
        return nodes

    async def _save(
        self, event: ui.ActionEventView | ui.SubmitEvent, expansion: DoorParameterization | None, *, base: int
    ) -> None:
        value = expansion.model_dump(mode="json", exclude_defaults=True) if expansion is not None else None
        await self.workspace.save_values(event.transaction, {FIELD_ID: value}, base_revision=base)

    async def _edit_axis(self, axis: OpeningAxis, event: ui.ActionEventView) -> None:
        current = read_axis(self.expansion, axis)
        base = self.workspace.revision
        measured = self.workspace.answers.get(f"opening_{axis}")
        adjustable = isinstance(current, AdjustableAxis)
        start = (
            current.minimum
            if isinstance(current, AdjustableAxis)
            else current.size
            if isinstance(current, FixedAxis)
            else None
        ) or (measured if isinstance(measured, int) else None)
        largest = (
            ""
            if not isinstance(current, AdjustableAxis) or current.maximum_kind == "unknown"
            else str(current.maximum)
            if current.maximum is not None
            else "no limit"
        )
        fields = (
            ui.forms.ChoiceField(
                key="kind",
                label=tr(t"expansion-axis-kind = This size is"),
                default="adjustable" if adjustable else "fixed",
                options=(
                    ui.forms.ChoiceOption("fixed", tr(t"expansion-fixed = Fixed"), "fixed"),
                    ui.forms.ChoiceOption("adjustable", tr(t"expansion-adjustable = Adjustable"), "adjustable"),
                ),
            ),
            ui.forms.IntField(
                key="start",
                label=tr(t"expansion-start = Size, or smallest size (blocks)"),
                description=tr(t"expansion-start-help = Leave blank if the source doesn't say."),
                required=False,
                minimum=1,
                default=start,
            ),
            ui.forms.TextField(
                key="largest",
                label=tr(t"expansion-largest = Largest size (blocks)"),
                description=tr(t"expansion-largest-help = Leave blank if unknown, or write: no limit"),
                required=False,
                maximum=20,
                default=largest or None,
            ),
            ui.forms.IntField(
                key="step",
                label=tr(t"expansion-step = Grows in steps of (blocks)"),
                description=tr(t"expansion-step-help = Leave blank if the source doesn't say."),
                required=False,
                minimum=1,
                default=current.step if isinstance(current, AdjustableAxis) else 1,
            ),
        )
        if isinstance(current, FormulaAxis):
            note = tr(t"expansion-axis-formula-note = This size follows a formula. Saving here replaces it.")
            items: tuple[Any, ...] = (ui.forms.FormText(note), *fields)
        else:
            items = fields

        def size(values: Mapping[str, object]) -> FixedAxis | AdjustableAxis:
            start = cast(int | None, values.get("start"))
            if values["kind"] == "fixed":
                return FixedAxis(start)
            kind, maximum = _largest(cast(str | None, values.get("largest")))
            parameter = current.parameter if isinstance(current, AdjustableAxis) else default_parameter(axis)
            return AdjustableAxis(
                parameter=parameter,
                minimum=start,
                maximum_kind=kind,
                maximum=maximum,
                step=cast(int | None, values.get("step")),
            )

        def validate(values: Mapping[str, object]) -> tuple[ui.forms.FormError, ...]:
            try:
                size(values)
            except (ValidationError, ValueError) as error:
                return (ui.forms.FormError(_first_error(error)),)
            return ()

        async def submitted(event: ui.SubmitEvent) -> None:
            edited = with_axis(self.expansion, axis, size(event.values), _sample(self.workspace.answers))
            await self._save(event, edited, base=base)

        await event.present_form(
            ui.forms.FormSpec(_AXIS_LABELS[axis], items, validator=validate),
            key=f"expansion-axis-{axis}",
            on_submit=submitted,
        )

    async def _edit_formulas(self, index: int, event: ui.ActionEventView) -> None:
        branch = self._branch(index)
        fields = (
            _text("label", tr(t"expansion-variant-name = Variant name"), branch.label, maximum=100),
            _text("opening_width", tr(t"expansion-opening-width = Opening width formula"), branch.opening_width),
            _text("opening_height", tr(t"expansion-opening-height = Opening height formula"), branch.opening_height),
            _text("opening_depth", tr(t"expansion-opening-depth = Opening depth formula"), branch.opening_depth),
            _text(
                "domain",
                tr(t"expansion-condition = Only when"),
                branch.domain,
                hint=tr(t"expansion-condition-help = For example: w >= 3 and w % 2 == 1"),
            ),
        )
        await self._branch_form(index, tr(t"expansion-formulas = Formulas"), fields, event)

    async def _edit_size(self, index: int, event: ui.ActionEventView) -> None:
        branch = self._branch(index)
        dimensions = branch.reported_build_dimensions()
        # Older imports kept a "Size" triple in the volume; it shows as the build size instead.
        legacy = branch.build_dimensions is None and dimensions is not None
        width, height, depth = (
            (_axis(dimensions.width), _axis(dimensions.height), _axis(dimensions.depth)) if dimensions else (None,) * 3
        )
        fields = (
            _text("build_width", tr(t"expansion-build-width = Build width formula"), width),
            _text("build_height", tr(t"expansion-build-height = Build height formula"), height),
            _text("build_depth", tr(t"expansion-build-depth = Build depth formula"), depth),
            _text(
                "volume",
                tr(t"expansion-volume = Volume formula"),
                None if legacy else branch.volume,
                hint=tr(t"expansion-volume-help = Only if it isn't width x height x depth."),
            ),
        )
        await self._branch_form(index, tr(t"expansion-size = Size and volume"), fields, event)

    async def _edit_timings(self, index: int, event: ui.ActionEventView) -> None:
        branch = self._branch(index)
        text = "\n".join(_timing_line(timing) for timing in branch.timings)
        fields = (
            ui.forms.FormText(
                md_tr(
                    t"expansion-timings-help = One per line, such as `opening: 2w+3 gt`. "
                    t"Kinds: opening, opening visible, opening reset, closing, closing visible, closing reset. "
                    t"Units: gt, rt or s."
                )
            ),
            ui.forms.TextAreaField(
                key="timings",
                label=tr(t"expansion-timings = Timings"),
                required=False,
                maximum=4000,
                default=text or None,
            ),
        )
        await self._branch_form(index, tr(t"expansion-timings = Timings"), fields, event)

    async def _branch_form(self, index: int, title: Text, items: tuple[Any, ...], event: ui.ActionEventView) -> None:
        base = self.workspace.revision

        def updated(values: Mapping[str, object]) -> DoorParameterization:
            current = self.expansion or DoorParameterization()
            branches = list(current.branches or (ExpansionBranch(),))
            branch = branches[index]
            changes: dict[str, object] = {
                key: _blank(values.get(key))
                for key in ("label", "opening_width", "opening_height", "opening_depth", "domain", "volume")
                if key in values
            }
            if "build_width" in values:
                axes = {axis: _build_axis(values.get(f"build_{axis}")) for axis in ("width", "height", "depth")}
                changes["build_dimensions"] = (
                    ExpansionBuildDimensions.model_validate(axes)
                    if any(value is not None for value in axes.values())
                    else None
                )
            if "timings" in values:
                changes["timings"] = _parse_timings(cast(str | None, values.get("timings")))
            branches[index] = ExpansionBranch.model_validate(branch.model_dump() | changes)
            return DoorParameterization.model_validate(current.model_dump() | {"branches": branches})

        def validate(values: Mapping[str, object]) -> tuple[ui.forms.FormError, ...]:
            try:
                updated(values)
            except (ValidationError, ValueError) as error:
                return (ui.forms.FormError(_first_error(error)),)
            return ()

        async def submitted(event: ui.SubmitEvent) -> None:
            await self._save(event, updated(event.values), base=base)

        await event.present_form(
            ui.forms.FormSpec(title, items, validator=validate), key=f"expansion-variant-{index}", on_submit=submitted
        )

    async def _add_variant(self, index: int, event: ui.ActionEventView) -> None:
        current = self.expansion or DoorParameterization()
        branches = list(current.branches or (ExpansionBranch(),))
        # A new variant starts as a copy of its sizes and formulas, without the source's evidence.
        copy = branches[index].model_copy(update={"label": None, "evidence": (), "completions": ()})
        branches.append(copy)
        self.variant = len(branches) - 1
        await self._save(event, current.model_copy(update={"branches": tuple(branches)}), base=self.workspace.revision)

    async def _remove_variant(self, index: int, event: ui.ActionEventView) -> None:
        current = self.expansion
        if current is None or len(current.branches) < 2:
            return
        branches = current.branches[:index] + current.branches[index + 1 :]
        self.variant = max(index - 1, 0)
        await self._save(event, current.model_copy(update={"branches": branches}), base=self.workspace.revision)

    async def _pick_variant(self, event: ui.ChoiceEvent) -> None:
        self.variant = int(event.selected[0])

    async def _pick_parameter(self, event: ui.ChoiceEvent) -> None:
        await self._parameter_form(event, event.selected[0])

    async def _add_parameter(self, event: ui.ActionEventView) -> None:
        await self._parameter_form(event, None)

    async def _parameter_form(self, event: ui.ActionEventView, name: str | None) -> None:
        current = self.expansion or DoorParameterization()
        parameter = next((item for item in current.parameters if item.name == name), None)
        base = self.workspace.revision
        largest = (
            ""
            if parameter is None or parameter.maximum_kind == "unknown"
            else str(parameter.maximum)
            if parameter.maximum is not None
            else "no limit"
        )
        steps = parameter.repeating_steps if parameter is not None else None
        items: tuple[Any, ...] = (
            *(
                ()
                if parameter is not None
                else (ui.forms.TextField(key="name", label=tr(t"expansion-parameter-name = Name"), maximum=64),)
            ),
            _text(
                "meaning",
                tr(t"expansion-parameter-meaning = What it measures"),
                parameter.meaning if parameter else None,
                maximum=200,
            ),
            ui.forms.IntField(
                key="minimum",
                label=tr(t"expansion-parameter-minimum = Smallest value"),
                required=False,
                minimum=0,
                default=parameter.minimum if parameter else None,
            ),
            ui.forms.TextField(
                key="largest",
                label=tr(t"expansion-parameter-largest = Largest value"),
                description=tr(t"expansion-largest-help = Leave blank if unknown, or write: no limit"),
                required=False,
                maximum=20,
                default=largest or None,
            ),
            ui.forms.TextField(
                key="steps",
                label=tr(t"expansion-parameter-steps = Steps"),
                description=tr(
                    t"expansion-parameter-steps-help = Repeating steps, such as 1 or 1, 2. Blank if unknown."
                ),
                required=False,
                maximum=100,
                default=", ".join(map(str, steps)) if steps else None,
            ),
        )

        def updated(values: Mapping[str, object]) -> DoorParameterization:
            kind, maximum = _largest(cast(str | None, values.get("largest")))
            raw_steps = _blank(values.get("steps"))
            words = [word for word in re.split(r"[,\s]+", raw_steps or "") if word]
            if not all(word.isdecimal() for word in words):
                message = Text.resolve(
                    tr(t"expansion-parameter-steps-invalid = Write steps as whole numbers, such as 1 or 1, 2.")
                )
                raise ValueError(message)
            repeating = tuple(map(int, words)) or None
            new_name = name or _blank(values.get("name")) or ""
            if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", new_name):
                message = Text.resolve(
                    tr(t"expansion-parameter-name-invalid = Use a name such as n or w2, as in formulas.")
                )
                raise ValueError(message)
            if parameter is None and new_name in {item.name for item in current.parameters}:
                message = Text.resolve(tr(t"expansion-parameter-name-taken = Another parameter has this name."))
                raise ValueError(message)
            fields = {
                "name": new_name,
                "meaning": _blank(values.get("meaning")),
                "minimum": values.get("minimum"),
                "maximum_kind": kind,
                "maximum": maximum,
                "initial_steps": (
                    (parameter.initial_steps if parameter and parameter.initial_steps is not None else ())
                    if repeating
                    else None
                ),
                "repeating_steps": repeating,
            }
            edited = ExpansionParameter.model_validate((parameter.model_dump() if parameter else {}) | fields)
            parameters = [edited if item.name == name else item for item in current.parameters]
            if parameter is None:
                parameters.append(edited)
            return DoorParameterization.model_validate(current.model_dump() | {"parameters": parameters})

        def validate(values: Mapping[str, object]) -> tuple[ui.forms.FormError, ...]:
            try:
                updated(values)
            except (ValidationError, ValueError) as error:
                return (ui.forms.FormError(_first_error(error)),)
            return ()

        async def submitted(event: ui.SubmitEvent) -> None:
            await self._save(event, updated(event.values), base=base)

        title = name or tr(t"expansion-add-parameter = Add parameter")
        await event.present_form(
            ui.forms.FormSpec(title, items, validator=validate), key="expansion-parameter", on_submit=submitted
        )

    def _branch(self, index: int) -> ExpansionBranch:
        expansion = self.expansion
        branches = expansion.branches if expansion is not None else ()
        return branches[index] if index < len(branches) else ExpansionBranch()

    async def _clear(self, event: PressEvent) -> None:
        await self._save(event, None, base=self.workspace.revision)

    async def _done(self, event: PressEvent) -> None:
        self.complete(event, None)


def _stated_axes(expansion: DoorParameterization) -> list[OpeningAxis]:
    return [axis for axis in OPENING_AXES if read_axis(expansion, axis) != FixedAxis(None)]


def _axis_text(size: AxisSize, *, editing: bool = False) -> Text:
    match size:
        case FixedAxis(size=None):
            return tr(t"expansion-axis-same = same as the schematic") if editing else Text("")
        case FixedAxis(size=value):
            return tr(t"expansion-axis-fixed = fixed at {value}")
        case AdjustableAxis():
            return _range_text(size.minimum, size.maximum_kind, size.maximum, size.step)
        case FormulaAxis(expression=expression):
            return md(t"`{expression}`")
    return tr(t"expansion-axis-varies = differs by variant")


def _range_text(minimum: int | None, kind: str, maximum: int | None, step: int | None) -> Text:
    start = str(minimum) if minimum is not None else "?"
    if kind == "unbounded":
        text = tr(t"expansion-range-unbounded = {start} and up")
    elif maximum is not None:
        text = tr(t"expansion-range-finite = {start} to {maximum}")
    else:
        text = tr(t"expansion-range-unknown = from {start}")
    if step is not None and step != 1:
        text = Text.join(" ", (text, tr(t"expansion-range-step = in steps of {step}")))
    return text


def _parameter_text(parameter: ExpansionParameter) -> Text:
    steps = parameter.repeating_steps
    step = steps[0] if steps and len(steps) == 1 else None
    text = _range_text(parameter.minimum, parameter.maximum_kind, parameter.maximum, step)
    return Text.join(" — ", (text, Text(parameter.meaning))) if parameter.meaning else text


def _variant_name(branch: ExpansionBranch, index: int) -> str:
    number = index + 1
    return branch.label or Text.resolve(tr(t"expansion-variant = Variant {number}"))


def _branch_text(branch: ExpansionBranch, index: int, *, several: bool) -> Text:
    lines: list[Text] = []
    if several:
        lines.append(md(t"**{_variant_name(branch, index)}**"))
    if branch.domain:
        lines.append(md(t"{tr(t'expansion-condition = Only when')}: `{branch.domain}`"))
    if (dimensions := branch.reported_build_dimensions()) is not None:
        size = " x ".join(_axis(value) or "?" for value in (dimensions.width, dimensions.height, dimensions.depth))
        lines.append(md(t"{tr(t'expansion-build-size = Build size')}: `{size}`"))
    elif branch.volume:
        lines.append(md(t"{tr(t'expansion-volume = Volume formula')}: `{branch.volume}`"))
    if branch.timings:
        lines.extend(md(t"`{_timing_line(timing)}`") for timing in branch.timings[:6])
    if not lines:
        lines.append(tr(t"expansion-no-formulas = No formulas yet."))
    return Text.join("\n", lines)


def _timing_line(timing: ExpansionTiming) -> str:
    variant = f" ({timing.variant})" if timing.variant else ""
    unit = f" {_UNIT_SUFFIXES[timing.unit]}" if timing.unit in _UNIT_SUFFIXES else ""
    return f"{timing.method.replace('_', ' ')}{variant}: {timing.expression}{unit}"


def _parse_timings(text: str | None) -> tuple[ExpansionTiming, ...]:
    """Read lines such as `opening (fast): 2w+3 gt`; the unit is optional."""
    timings: list[ExpansionTiming] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        match = _TIMING_LINE.match(line)
        method = match.group(1).strip().casefold().replace(" ", "_") if match else ""
        if match is None or method not in _METHODS:
            message = Text.resolve(tr(t"expansion-timing-invalid = Can't read this timing: {line}"))
            raise ValueError(message)
        expression, unit = match.group(3), "unknown"
        if len(words := expression.rsplit(maxsplit=1)) == 2 and words[1].casefold() in _UNITS:
            expression, unit = words[0], _UNITS[words[1].casefold()]
        timings.append(
            ExpansionTiming.model_validate(
                {"method": method, "expression": expression, "unit": unit, "variant": match.group(2) or None}
            )
        )
    return tuple(timings)


def _largest(raw: str | None) -> tuple[Literal["unknown", "finite", "unbounded"], int | None]:
    text = (raw or "").strip().casefold()
    if not text:
        return "unknown", None
    if text in _NO_LIMIT:
        return "unbounded", None
    if text.isdecimal():
        return "finite", int(text)
    message = Text.resolve(tr(t"expansion-largest-invalid = Write a number of blocks, no limit, or leave it blank."))
    raise ValueError(message)


def _sample(answers: Mapping[str, JSONValue]) -> tuple[int | None, int | None, int | None]:
    def axis(field_id: str) -> int | None:
        value = answers.get(field_id)
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None

    return axis("opening_width"), axis("opening_height"), axis("opening_depth")


def _sample_text(review: ExpansionReview) -> Text | None:
    match review.sample:
        case PointStatus.SUPPORTED:
            tone = ui.Tone.SUCCESS
            message = tr(t"expansion-sample-supported = Covers the size in your schematic.")
        case PointStatus.OUTSIDE_DOMAIN:
            tone = ui.Tone.WARNING
            message = tr(t"expansion-sample-outside = Doesn't cover the size in your schematic. Check the ranges.")
        case PointStatus.UNRESOLVED:
            tone = ui.Tone.NEUTRAL
            message = tr(
                t"expansion-sample-unresolved = Squid can't tell whether this covers the size in your schematic."
            )
        case PointStatus.UNMAPPED:
            tone = ui.Tone.WARNING
            message = tr(
                t"expansion-sample-unmapped = Give an opening width and height so Squid knows which sizes this covers."
            )
        case None:
            return None
    return Text(t"{tone.status_marker}{message}")


def _path_text(path: str) -> Text:
    """Name the field a diagnostic path such as `branches[1].timings[0]` points at."""
    match = re.match(r"(branches|parameters)\[(\d+)\]\.?([a-z_]*)", path)
    if match is None:
        return Text(path)
    number = int(match.group(2)) + 1
    if match.group(1) == "parameters":
        return tr(t"expansion-path-parameter = Parameter {number}")
    field = match.group(3).replace("_", " ") or Text.resolve(tr(t"expansion-path-opening = opening"))
    return tr(t"expansion-path-variant = Variant {number} {field}")


def _text(
    key: str, label: Text, value: str | None, *, maximum: int = 500, hint: Text | None = None
) -> ui.forms.TextField[Literal[False]]:
    # Leave room for imported text longer than *maximum*, which the form would otherwise cut on save.
    limit = max(maximum, len(value or ""))
    return ui.forms.TextField(key=key, label=label, description=hint, required=False, maximum=limit, default=value)


def _blank(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _axis(value: int | str | None) -> str | None:
    return str(value) if value is not None else None


def _build_axis(value: object) -> int | str | None:
    text = _blank(value)
    if text is None:
        return None
    return int(text) if text.isdecimal() and int(text) > 0 else text


def _first_error(error: ValidationError | ValueError) -> str:
    if isinstance(error, ValidationError):
        return error.errors(include_url=False)[0]["msg"].removeprefix("Value error, ")
    return str(error)
