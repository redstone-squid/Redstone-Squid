"""Slack SDK drawing for message, modal, and App Home scenes."""

from dataclasses import replace
from datetime import date, time
from typing import Any, cast

import pytest
from slack_sdk.models.blocks import (
    ActionsBlock,
    ButtonElement,
    CardBlock,
    CarouselBlock,
    CheckboxesElement,
    ConversationSelectElement,
    DatePickerElement,
    HeaderBlock,
    InputBlock,
    NumberInputElement,
    PlainTextInputElement,
    RadioButtonsElement,
    SectionBlock,
    StaticMultiSelectElement,
    TableBlock,
    UserSelectElement,
)
from slack_sdk.models.views import View

import squid_ui as ui
import squid_ui.ext.slack as slack
from squid_ui import scene
from squid_ui.content.entity import ConversationType, EntityKind, EntityRef, EntityType
from squid_ui.ext.slack import scene as slack_scene
from squid_ui.ext.slack.adapter import SlackAdapterCapability
from squid_ui.interactions import ActionEvent, SubmitEvent, forms


async def _ignore(_event: object) -> None: ...


async def _pressed(_event: ActionEvent) -> None: ...


async def _submitted(_event: SubmitEvent) -> None: ...


async def _entities_changed(_event: ui.EntityEvent) -> None: ...


def test_message_renderer_draws_sdk_blocks_and_client_kwargs() -> None:
    result = ui.planning.plan(
        ui.stack(
            ui.heading("Build review"),
            ui.paragraph("Ready for *review*."),
            ui.actions(
                ui.action("Approve", _pressed, key="approve", tone=ui.Tone.SUCCESS),
                ui.link("Source", "https://example.com/build", key="source"),
                key="actions",
                overflow="menu",
            ),
        ),
        target=slack.SLACK_MESSAGE_SDK343,
    )

    payload = slack.MessageRenderer().draw(result.scene, plan=result)

    assert isinstance(payload.blocks[0], HeaderBlock)
    assert isinstance(payload.blocks[1], SectionBlock)
    actions = cast(ActionsBlock, payload.blocks[2])
    approve = cast(ButtonElement, actions.elements[0])
    source = cast(ButtonElement, actions.elements[1])
    assert approve.action_id == "approve"
    assert approve.style == "primary"
    assert source.action_id is not None
    assert source.action_id.startswith("squid:url:")
    assert payload.to_kwargs() == {"text": payload.text, "blocks": list(payload.blocks)}
    assert [block.to_dict()["type"] for block in payload.blocks] == ["header", "section", "actions"]


def test_message_renderer_resolves_stored_and_injected_asset_urls() -> None:
    stored = ui.assets.Asset(
        "report",
        "report.txt",
        "text/plain",
        ui.assets.StoredAsset("https://example.com/report.txt"),
    )
    result = ui.planning.plan(
        ui.download(stored, label="Report", key="report-download"),
        target=slack.SLACK_MESSAGE_SDK343,
    )

    stored_payload = slack.MessageRenderer().draw(result.scene, plan=result)
    stored_button = cast(ButtonElement, cast(ActionsBlock, stored_payload.blocks[0]).elements[0])
    assert stored_button.url == "https://example.com/report.txt"

    resolved_payload = slack.MessageRenderer(asset_resolver=lambda asset: f"https://cdn.example.com/{asset.name}").draw(
        result.scene
    )
    resolved_button = cast(ButtonElement, cast(ActionsBlock, resolved_payload.blocks[0]).elements[0])
    assert resolved_button.url == "https://cdn.example.com/report.txt"


def test_modal_renderer_maps_every_portable_field_family() -> None:
    spec = forms.FormSpec(
        "Edit build",
        (
            forms.TextField("Name", "name", maximum=80),
            forms.IntField("Ticks", "ticks", minimum=1, maximum=20),
            forms.DateField("Built", "built", default=date(2026, 8, 29)),
            forms.BoolField("Published", "published", default=True),
            forms.ChoiceField(
                "State",
                "state",
                options=(
                    forms.ChoiceOption("draft", "Draft", "draft"),
                    forms.ChoiceOption("ready", "Ready", "ready"),
                ),
            ),
            forms.MultiChoiceField(
                "Tags",
                "tags",
                options=tuple(forms.ChoiceOption(name, name, name) for name in ("Door", "Piston", "Torch")),
                maximum=2,
                default=("Door",),
            ),
        ),
    )
    result = ui.planning.plan(
        ui.form_trigger("Save", spec, key="edit-build", on_submit=_submitted),
        target=slack.SLACK_MODAL_SDK343,
    )

    view = slack.ModalRenderer().draw(result.scene, plan=result)

    assert isinstance(view, View)
    assert view.type == "modal"
    assert view.callback_id == "edit-build"
    assert all(isinstance(block, InputBlock) for block in view.blocks)
    input_blocks = cast(list[InputBlock], view.blocks)
    assert [type(block.element) for block in input_blocks] == [
        PlainTextInputElement,
        NumberInputElement,
        DatePickerElement,
        CheckboxesElement,
        RadioButtonsElement,
        StaticMultiSelectElement,
    ]
    payload = view.to_dict()
    assert payload["submit"]["text"] == "Save"
    tags = payload["blocks"][-1]["element"]
    assert tags["max_selected_items"] == 2
    assert tags["initial_options"][0]["value"] == "Door"


def test_modal_pickers_keep_precise_and_invalid_prefills_editable() -> None:
    spec = forms.FormSpec(
        "Schedule",
        (
            forms.TimeField("Start", "start", default=time(8, 5)),
            forms.TimeField("End", "end", default=time(9, 0, 3)),
            forms.DateField("Day", "day"),
        ),
        prefill={"day": "tomorrow"},
    )
    result = ui.planning.plan(
        ui.form_trigger("Save", spec, key="schedule", on_submit=_submitted),
        target=slack.SLACK_MODAL_SDK343,
    )

    blocks = slack.ModalRenderer().draw(result.scene, plan=result).to_dict()["blocks"]

    assert blocks[0]["element"]["initial_time"] == "08:05"
    assert blocks[1]["element"]["initial_value"] == "09:00:03"
    assert blocks[2]["element"]["initial_value"] == "tomorrow"


def test_native_entity_selectors_draw_to_sdk_models() -> None:
    user = ui.entity_picker(
        key="reviewer",
        entity_type=EntityType.USER,
        selection=(EntityRef(EntityKind.USER, "U123"),),
        on_change=_entities_changed,
    )
    conversation = ui.entity_picker(
        key="conversation",
        entity_type=EntityType.CONVERSATION,
        conversation_types=(ConversationType.WORKSPACE_PUBLIC, ConversationType.WORKSPACE_PRIVATE),
        on_change=_ignore,
    )
    result = ui.planning.plan(ui.stack(user, conversation), target=slack.SLACK_HOME_SDK343)

    view = slack.HomeRenderer().draw(result.scene, plan=result)
    elements = [cast(ActionsBlock, block).elements[0] for block in view.blocks]

    assert isinstance(elements[0], UserSelectElement)
    assert elements[0].initial_user == "U123"
    assert isinstance(elements[1], ConversationSelectElement)
    assert elements[1].filter is not None
    assert elements[1].filter.include == ["public", "private"]


def test_home_renderer_draws_current_table_card_and_carousel_models() -> None:
    headers = tuple(slack_scene.SlackText(label, slack_scene.SlackTextKind.PLAIN) for label in ("Build", "Status"))
    body = slack_scene.SlackHomeView(
        (
            slack_scene.SlackTable((headers,)),
            slack_scene.SlackCard(title=slack_scene.SlackText("Solo"), description=slack_scene.SlackText("One card")),
            slack_scene.SlackCarousel(
                (
                    slack_scene.SlackCard(title=slack_scene.SlackText("One")),
                    slack_scene.SlackCard(title=slack_scene.SlackText("Two")),
                )
            ),
        )
    )
    document = scene.Scene(scene.Codec.protocol, "slack.block-kit.home", 1, body)

    view = slack.HomeRenderer().draw(document)

    assert [type(block) for block in view.blocks] == [TableBlock, CardBlock, CarouselBlock]
    assert view.to_dict()["blocks"][0]["rows"][0][0] == {"type": "raw_text", "text": "Build"}


@pytest.mark.parametrize("title", [slack_scene.SlackText("Piston door"), None])
def test_card_images_serialize_as_image_elements(title: slack_scene.SlackText | None) -> None:
    card = slack_scene.SlackCard(title=title, image_url="https://example.com/door.png")
    body = slack_scene.SlackHomeView((card, slack_scene.SlackCarousel((card,))))
    document = scene.Scene(scene.Codec.protocol, "slack.block-kit.home", 1, body)

    blocks = slack.HomeRenderer().draw(document).to_dict()["blocks"]

    expected = {
        "type": "image",
        "image_url": "https://example.com/door.png",
        "alt_text": "Piston door" if title else "Card image",
    }
    assert blocks[0]["hero_image"] == expected
    assert blocks[1]["elements"][0]["hero_image"] == expected


@pytest.mark.parametrize(
    ("changed", "match"),
    [
        ({"protocol": 99}, "scene protocol"),
        ({"target": "slack.block-kit.home"}, "cannot draw target"),
        ({"target_version": 2}, "target version"),
    ],
)
def test_renderer_rejects_the_wrong_scene_contract(changed: dict[str, Any], match: str) -> None:
    document = scene.Scene(scene.Codec.protocol, "slack.block-kit.message", 1, slack_scene.SlackMessage("Hello"))

    with pytest.raises(ui.DrawInvariantError, match=match):
        slack.MessageRenderer().draw(replace(document, **changed))


def test_renderer_rejects_missing_capability_and_surface_violations() -> None:
    profile = slack.slack_sdk_adapter_profile(
        "limited-sdk",
        ">=3.43,<3.44",
        capabilities=frozenset({SlackAdapterCapability.RENDER_SLACK_HOME}),
    )
    message = scene.Scene(scene.Codec.protocol, "slack.block-kit.message", 1, slack_scene.SlackMessage("Hello"))
    invalid_home = scene.Scene(
        scene.Codec.protocol,
        "slack.block-kit.home",
        1,
        slack_scene.SlackHomeView(
            (slack_scene.SlackInput("field", slack_scene.SlackText("Field"), slack_scene.SlackTextInput("field")),)
        ),
    )

    with pytest.raises(ui.DrawInvariantError, match="lacks"):
        slack.MessageRenderer(adapter=profile).draw(message)
    with pytest.raises(ui.DrawInvariantError, match="cannot contain input"):
        slack.HomeRenderer().draw(invalid_home)


def test_message_renderer_refuses_unresolved_or_insecure_assets() -> None:
    metadata = scene.Asset(key="report", name="report.txt", media_type="text/plain")
    button = slack_scene.SlackButton(
        slack_scene.SlackText("Report", slack_scene.SlackTextKind.PLAIN),
        asset=slack_scene.SlackAssetRef("report", "report.txt", "text/plain"),
    )
    document = scene.Scene(
        scene.Codec.protocol,
        "slack.block-kit.message",
        1,
        slack_scene.SlackMessage("Report", (slack_scene.SlackActions((button,)),)),
        (metadata,),
    )

    with pytest.raises(ui.DrawInvariantError, match="public HTTPS URL"):
        slack.MessageRenderer().draw(document)
    with pytest.raises(ui.DrawInvariantError, match="public HTTPS URL"):
        slack.MessageRenderer(asset_resolver=lambda _asset: "http://example.com/report.txt").draw(document)


def test_sdk_validation_is_reported_as_a_draw_invariant() -> None:
    document = scene.Scene(
        scene.Codec.protocol,
        "slack.block-kit.message",
        1,
        slack_scene.SlackMessage(
            "Hello", (slack_scene.SlackHeader(slack_scene.SlackText("x" * 151, slack_scene.SlackTextKind.PLAIN)),)
        ),
    )

    with pytest.raises(ui.DrawInvariantError, match="header text"):
        slack.MessageRenderer().draw(document)
