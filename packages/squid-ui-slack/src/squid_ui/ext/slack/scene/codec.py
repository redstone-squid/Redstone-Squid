"""Convert Slack scene bodies to and from the scene protocol's JSON objects.

These objects use the scene vocabulary, not Slack API request shapes. The Slack
frontend performs that final conversion after resolving actions and assets.
"""

from pydantic import TypeAdapter

from squid_ui.ext.slack.scene import model as m
from squid_ui.ext.slack.scene.model import (
    SlackActions,
    SlackBlock,
    SlackBody,
    SlackCard,
    SlackCarousel,
    SlackElement,
    SlackInput,
    SlackSection,
    SlackSelect,
    SlackSelectKind,
)
from squid_ui.scene.codec import CodecError, JsonObject, JsonReader, SceneDialect, SceneSchema

_ELEMENT_TYPES: tuple[type[SlackElement], ...] = (
    m.SlackButton,
    m.SlackSelect,
    m.SlackTextInput,
    m.SlackNumberInput,
    m.SlackDatePicker,
    m.SlackTimePicker,
    m.SlackCheckboxes,
    m.SlackRadioButtons,
)
_BLOCK_TYPES: tuple[type[SlackBlock], ...] = (
    m.SlackSection,
    m.SlackRichText,
    m.SlackHeader,
    m.SlackContext,
    m.SlackDivider,
    m.SlackImage,
    m.SlackActions,
    m.SlackInput,
    m.SlackTable,
    m.SlackCard,
    m.SlackCarousel,
    m.SlackAlert,
)

SCHEMA = SceneSchema[SlackBody](
    tagged=(
        (m.SlackButton, "slack_button", "button"),
        (m.SlackSelect, "slack_select", "select"),
        (m.SlackTextInput, "slack_text_input", "text_input"),
        (m.SlackNumberInput, "slack_number_input", "number_input"),
        (m.SlackDatePicker, "slack_date_picker", "date_picker"),
        (m.SlackTimePicker, "slack_time_picker", "time_picker"),
        (m.SlackCheckboxes, "slack_checkboxes", "checkboxes"),
        (m.SlackRadioButtons, "slack_radio_buttons", "radio_buttons"),
        (m.SlackSection, "slack_section", "section"),
        (m.SlackRichText, "slack_rich_text", "rich_text"),
        (m.SlackHeader, "slack_header", "header"),
        (m.SlackContext, "slack_context", "context"),
        (m.SlackDivider, "slack_divider", "divider"),
        (m.SlackImage, "slack_image", "image"),
        (m.SlackActions, "slack_actions", "actions"),
        (m.SlackInput, "slack_input", "input"),
        (m.SlackTable, "slack_table", "table"),
        (m.SlackCard, "slack_card", "card"),
        (m.SlackCarousel, "slack_carousel", "carousel"),
        (m.SlackAlert, "slack_alert", "alert"),
        (m.SlackMessage, "slack_message", "slack_message"),
        (m.SlackModalView, "slack_modal", "slack_modal"),
        (m.SlackHomeView, "slack_home", "slack_home"),
    ),
    bodies=(m.SlackMessage, m.SlackModalView, m.SlackHomeView),
    plain=(
        ("slack_text", m.SlackText),
        ("slack_span", m.SlackSpan),
        ("slack_date", m.SlackDate | None),
        ("slack_option", m.SlackOption),
        ("slack_action", m.SlackActionRef | None),
        ("slack_route", m.SlackRouteRef | None),
    ),
    required={
        m.SlackText: ("content", "kind", "emoji", "verbatim"),
        m.SlackSpan: ("content", "bold", "italic", "underline", "strike", "code", "url", "date"),
        m.SlackDate: ("timestamp", "format"),
        m.SlackOption: ("label", "value", "description"),
        m.SlackActionRef: ("action", "mode"),
        m.SlackRouteRef: ("route_id",),
    },
    unions={
        "slack_element": _ELEMENT_TYPES,
        "slack_input_element": (
            m.SlackSelect,
            m.SlackTextInput,
            m.SlackNumberInput,
            m.SlackDatePicker,
            m.SlackTimePicker,
            m.SlackCheckboxes,
            m.SlackRadioButtons,
        ),
        "slack_block": _BLOCK_TYPES,
    },
    renames={m.SlackSelect: {"kind": "select_kind"}},
)


class SlackSceneCodecError(CodecError):
    """A Slack scene body has an invalid shape."""


_json = JsonReader(SlackSceneCodecError)


_KINDS = {model: kind for model, _, kind in SCHEMA.tagged}
_ELEMENT_ADAPTERS = {_KINDS[model]: TypeAdapter(model) for model in _ELEMENT_TYPES}
_BLOCK_ADAPTERS = {_KINDS[model]: TypeAdapter(model) for model in _BLOCK_TYPES}
_BODY_ADAPTERS = {_KINDS[model]: TypeAdapter(model) for model in SCHEMA.bodies}


def _element(value: SlackElement) -> dict[str, object]:
    kind = _KINDS[type(value)]
    payload = _ELEMENT_ADAPTERS[kind].dump_python(value, mode="json")
    if isinstance(value, SlackSelect):
        payload["select_kind"] = payload.pop("kind")
    return {"kind": kind, **payload}


def _element_from(value: object) -> SlackElement:
    raw = _json.require_object(value, name="Slack element")
    kind = _json.string(raw, "kind")
    adapter = _ELEMENT_ADAPTERS.get(kind)
    if adapter is None:
        message = f"unknown Slack element kind {kind!r}"
        raise SlackSceneCodecError(message)
    payload = {key: item for key, item in raw.items() if key != "kind"}
    if kind == "select":
        payload["kind"] = payload.pop("select_kind", SlackSelectKind.STATIC)
    return _json.validate(adapter, payload)


def _block(value: SlackBlock) -> dict[str, object]:
    kind = _KINDS[type(value)]
    children: dict[str, object] = {}
    if isinstance(value, SlackSection) and value.accessory is not None:
        children["accessory"] = _element(value.accessory)
    elif isinstance(value, SlackActions):
        children["elements"] = [_element(item) for item in value.elements]
    elif isinstance(value, SlackInput):
        children["element"] = _element(value.element)
    elif isinstance(value, SlackCard):
        children["actions"] = [_element(item) for item in value.actions]
    elif isinstance(value, SlackCarousel):
        children["cards"] = [_block(item) for item in value.cards]
    # Preserve the field positions in the wire format but skip the untagged
    # copies of the children we have already serialized.
    payload = _BLOCK_ADAPTERS[kind].dump_python(
        value, mode="json", exclude={key: {"__all__": True} for key in children} or None
    )
    return {"kind": kind, **payload, **children}


def _block_from(value: object) -> SlackBlock:
    raw = _json.require_object(value, name="Slack block")
    kind = _json.string(raw, "kind")
    adapter = _BLOCK_ADAPTERS.get(kind)
    if adapter is None:
        message = f"unknown Slack block kind {kind!r}"
        raise SlackSceneCodecError(message)
    payload = {key: item for key, item in raw.items() if key != "kind"}
    if kind == "section" and payload.get("accessory") is not None:
        payload["accessory"] = _element_from(payload["accessory"])
    elif kind == "actions":
        payload["elements"] = tuple(_element_from(item) for item in _json.array(payload, "elements"))
    elif kind == "input":
        payload["element"] = _element_from(payload.get("element"))
    elif kind == "card":
        payload["actions"] = tuple(_element_from(item) for item in _json.array(payload, "actions"))
    elif kind == "carousel":
        payload["cards"] = tuple(_block_from(item) for item in _json.array(payload, "cards"))
    return _json.validate(adapter, payload)


def slack_body_to_dict(body: SlackBody) -> dict[str, object]:
    """Encode one Slack body into canonical JSON-compatible data."""
    payload = _BODY_ADAPTERS[body.KIND].dump_python(body, mode="json", exclude={"blocks": {"__all__": True}})
    payload["blocks"] = [_block(block) for block in body.blocks]
    return {"kind": body.KIND, **payload}


def slack_body_from_dict(raw: JsonObject) -> SlackBody:
    """Decode a Slack body using its tagged block and element contracts."""
    kind = _json.string(raw, "kind")
    adapter = _BODY_ADAPTERS.get(kind)
    if adapter is None:
        message = f"unknown Slack body kind {kind!r}"
        raise SlackSceneCodecError(message)
    payload = {key: item for key, item in raw.items() if key != "kind"}
    payload["blocks"] = tuple(_block_from(block) for block in _json.array(raw, "blocks"))
    return _json.validate(adapter, payload)


DIALECT = SceneDialect[SlackBody].from_schema("slack", m, SCHEMA, slack_body_to_dict, slack_body_from_dict)


__all__ = ["SlackSceneCodecError", "slack_body_from_dict", "slack_body_to_dict"]
