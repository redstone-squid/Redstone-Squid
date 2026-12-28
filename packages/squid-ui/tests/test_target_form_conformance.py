"""A rejected form preserves the reader's answers on each native form surface."""

from collections.abc import Callable, Mapping
from typing import Any, cast

import discord
import pytest
from bs4 import BeautifulSoup

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.ext.discord.modal import build_form_modal
from squid_ui.ext.discord.native_items import ColorPicker
from squid_ui.interactions import forms


async def _submit(_event: ui.SubmitEvent) -> None: ...


async def _discord_submit(_interaction: discord.Interaction, _values: dict[str, object]) -> None: ...


def _discord_answers(spec: forms.FormSpec) -> dict[str, object]:
    modal = build_form_modal(spec, on_submit=_discord_submit)
    name, public, group, color = [label.component for label in modal.children if isinstance(label, discord.ui.Label)]
    assert isinstance(name, discord.ui.TextInput) and name.required
    assert isinstance(public, discord.ui.Checkbox)
    assert isinstance(group, discord.ui.RadioGroup | discord.ui.Select) and not group.required
    assert isinstance(color, ColorPicker)
    assert modal.to_dict()["components"][3]["component"]["type"] == 28
    raw = {"type": 28, "custom_id": "color", "value": color.default}
    modal._refresh(cast(discord.Interaction, None), cast(Any, [{"type": 18, "component": raw}]), {})
    return {
        "name": name.default,
        "public": public.default,
        "group": next((option.value for option in group.options if option.default), None),
        "color": color.value,
    }


def _slack_answers(spec: forms.FormSpec) -> dict[str, object]:
    result = ui.planning.plan(ui.form_trigger("Save", spec, key="edit"), target=squid_ui.ext.slack.modal())
    view = squid_ui.ext.slack.ModalRenderer().draw(result.scene, plan=result)
    name, public, group, color = view.to_dict()["blocks"]
    assert name["element"]["type"] == "plain_text_input" and not name.get("optional")
    assert public["element"]["type"] == "checkboxes" and public["optional"]
    assert group["element"]["type"] == "static_select" and group["optional"]
    return {
        "name": name["element"].get("initial_value"),
        "public": [option["value"] for option in public["element"].get("initial_options", [])],
        "group": group["element"].get("initial_option", {}).get("value"),
        "color": color["element"].get("initial_value"),
    }


def _html_answers(spec: forms.FormSpec) -> dict[str, object]:
    result = ui.planning.plan(ui.form_trigger("Save", spec, key="edit"), target=squid_ui.ext.html.target())
    page = BeautifulSoup(squid_ui.ext.html.Renderer().draw(result.scene, plan=result), "html.parser")
    name = page.select_one("input[name=name][required]")
    public = page.select_one("input[name=public][type=checkbox]")
    group = page.select_one("select[name=group]")
    assert name is not None
    assert public is not None and not public.has_attr("required")
    assert group is not None and not group.has_attr("required")
    assert group.select_one('option[value=""]:not([disabled])') is not None
    # A browser selects the first option of a single select when none is marked selected.
    selected = group.select_one("option[selected]") or group.select_one("option")
    assert selected is not None
    color = page.select_one("input[name=color][type=color]")
    assert color is not None
    values: dict[str, object] = {
        "name": name.get("value"),
        "group": selected.get("value"),
        "color": color.get("value"),
    }
    if public.has_attr("checked"):
        values["public"] = "on"
    return values


@pytest.mark.parametrize("answers", [_discord_answers, _slack_answers, _html_answers], ids=["discord", "slack", "html"])
async def test_validation_retry_preserves_cleared_answers(
    answers: Callable[[forms.FormSpec], dict[str, object]],
) -> None:
    def validate(values: Mapping[str, object]) -> tuple[forms.FormError, ...]:
        return (forms.FormError("Name already taken"),) if values["name"] == "Taken" else ()

    spec = forms.FormSpec(
        "Edit profile",
        (
            forms.TextField("Name", "name", default="Original"),
            forms.BoolField("Public", "public", default=True),
            forms.ChoiceField(
                "Group",
                "group",
                default=42,
                required=False,
                options=(forms.ChoiceOption("club", "Club", 42), forms.ChoiceOption("team", "Team", 56)),
            ),
            forms.ColorField("Color", "color", default=0x3498DB),
        ),
        validator=validate,
        on_submit=_submit,
    )
    initial = await spec.evaluate(answers(spec))
    assert not initial.errors
    assert not initial.changes
    assert initial.values == {"name": "Original", "public": True, "group": 42, "color": 0x3498DB}

    # A transport can omit an unchecked box or a cleared selection entirely.
    rejected = await spec.evaluate({"name": "Taken", "color": 0xE67E22})
    assert len(rejected.errors) == 1
    retry = spec.for_retry(rejected)
    restored = answers(retry)
    assert restored["name"] == "Taken"

    accepted = await retry.evaluate({**restored, "name": "Available"})
    assert not accepted.errors
    assert accepted.changes == accepted.values
    assert accepted.values == {"name": "Available", "public": False, "group": None, "color": 0xE67E22}
