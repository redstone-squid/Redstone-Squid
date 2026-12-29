"""Construct portable bindings for both fresh offers and retained pages."""

from typing import Any

from squid_ui.authoring import semantic as sem
from squid_ui.content.text import TextLike
from squid_ui.interactions import ActionBinding
from squid_ui.interactions.choices import SelectionWindow
from squid_ui.interactions.forms import FormBinding
from squid_ui.paths import Key, Path
from squid_ui.planning.interaction_handlers import (
    ChoiceCommit,
    ChooseChoice,
    EntityCommit,
    FlipToggle,
    PresentForm,
    SelectChoices,
    SelectEntities,
    SelectEntityFallback,
)

type ProjectedControl = (
    sem.Action[Any] | sem.Choices[Any] | sem.Toggle[Any] | sem.FormTrigger[Any] | sem.EntityPicker[Any]
)


def action_binding(key: str, label: TextLike, press: sem.Press[Any]) -> ActionBinding:
    return ActionBinding(
        key,
        press.handler,
        press.policy.mode,
        guard=press.policy.guard,
        guard_path=press.handler.owner if isinstance(press.handler, ChooseChoice) else None,
        busy=press.policy.busy,
        label=label,
        record=press.record,
    )


def form_binding(
    key: str, control: sem.FormTrigger[Any], capabilities: frozenset[str]
) -> tuple[ActionBinding, FormBinding[Any]]:
    spec = control.spec.adapt(capabilities)
    form = FormBinding(key, spec, control.label, control.record, unavailable=control.unavailable)
    trigger = ActionBinding(
        key,
        PresentForm(spec, key, control.label, control.record),
        control.mode,
        guard=control.guard,
        label=control.label,
    )
    return trigger, form


def toggle_binding(key: str, control: sem.Toggle[Any], label: TextLike) -> ActionBinding:
    return control.on.policy.bind(key, FlipToggle(control, control.on.value), label=label)


def choice_binding(
    key: str,
    control: sem.Choices[Any],
    selection: sem.ChoiceOwnership[Any],
    window: SelectionWindow | None = None,
    *,
    guard_path: Path | None = None,
) -> ActionBinding:
    options: dict[str, Key] = {str(choice.key): choice.key for choice in control.choices if choice.available}
    return selection.policy.bind(
        key,
        SelectChoices(
            ChoiceCommit(selection),
            options,
            window or SelectionWindow(frozenset(options)),
            control.minimum,
            control.maximum,
            available=control.available,
            preserve_hidden=window is not None,
        ),
        guard_path=guard_path,
    )


def entity_binding(key: str, control: sem.EntityPicker[Any], *, fallback: bool) -> ActionBinding:
    commit = EntityCommit(control.selection, control.entity_type, control.minimum, control.maximum)
    if not fallback:
        return control.selection.policy.bind(key, SelectEntities(commit))
    by_key = {choice.ref.encode(): choice.ref for choice in control.choices if choice.available}
    return control.selection.policy.bind(key, SelectEntityFallback(commit, by_key))
