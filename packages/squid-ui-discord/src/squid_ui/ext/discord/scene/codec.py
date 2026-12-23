"""Canonical wire encoding for this target's scene bodies."""

import json
from typing import Any

from pydantic import BaseModel, TypeAdapter, ValidationError

from squid_ui.content.emoji import Emoji
from squid_ui.content.entity import EntityRef
from squid_ui.ext.discord.scene import model as m
from squid_ui.ext.discord.scene.model import (
    Button,
    ClassicMessage,
    ClassicRow,
    Collapsible,
    ComponentsV2,
    EntitySelect,
    Extension,
    File,
    Gallery,
    Link,
    Node,
    OverflowMenu,
    Panel,
    PremiumButton,
    RoutedButton,
    RoutedSelect,
    Row,
    Section,
    Select,
    Separator,
    Text,
    Thumbnail,
    Time,
    ZonedTime,
)
from squid_ui.scene.codec import CodecError, JsonObject, JsonReader, SceneDialect, SceneSchema

SCHEMA = SceneSchema[ComponentsV2 | ClassicMessage](
    tagged=(
        (m.Text, m.Text.KIND, m.Text.KIND),
        (m.Time, m.Time.KIND, m.Time.KIND),
        (m.ZonedTime, m.ZonedTime.KIND, m.ZonedTime.KIND),
        (m.File, m.File.KIND, m.File.KIND),
        (m.Separator, m.Separator.KIND, m.Separator.KIND),
        (m.Link, m.Link.KIND, m.Link.KIND),
        (m.Button, m.Button.KIND, m.Button.KIND),
        (m.Row, m.Row.KIND, m.Row.KIND),
        (m.Select, m.Select.KIND, m.Select.KIND),
        (m.RoutedSelect, m.RoutedSelect.KIND, m.RoutedSelect.KIND),
        (m.EntitySelect, m.EntitySelect.KIND, m.EntitySelect.KIND),
        (m.RoutedButton, m.RoutedButton.KIND, m.RoutedButton.KIND),
        (m.PremiumButton, m.PremiumButton.KIND, m.PremiumButton.KIND),
        (m.OverflowMenu, m.OverflowMenu.KIND, m.OverflowMenu.KIND),
        (m.Thumbnail, m.Thumbnail.KIND, m.Thumbnail.KIND),
        (m.Gallery, m.Gallery.KIND, m.Gallery.KIND),
        (m.Section, m.Section.KIND, m.Section.KIND),
        (m.Panel, m.Panel.KIND, m.Panel.KIND),
        (m.Collapsible, m.Collapsible.KIND, m.Collapsible.KIND),
        (m.Extension, m.Extension.KIND, m.Extension.KIND),
        (m.ComponentsV2, m.ComponentsV2.KIND, m.ComponentsV2.KIND),
        (m.ClassicMessage, m.ClassicMessage.KIND, m.ClassicMessage.KIND),
    ),
    bodies=(m.ComponentsV2, m.ClassicMessage),
    plain=(("embed", m.Embed), ("classic_row", m.ClassicRow)),
    required={
        m.ClassicRow: ("controls",),
        m.Option: ("label", "value", "description", "default"),
        m.GalleryItem: ("url", "description"),
        Emoji: ("name", "id", "animated"),
        EntityRef: ("kind", "id"),
    },
    unions={
        "node": (
            m.Text,
            m.Time,
            m.ZonedTime,
            m.File,
            m.Separator,
            m.Link,
            m.Button,
            m.Row,
            m.Select,
            m.RoutedSelect,
            m.EntitySelect,
            m.RoutedButton,
            m.PremiumButton,
            m.OverflowMenu,
            m.Thumbnail,
            m.Gallery,
            m.Section,
            m.Panel,
            m.Collapsible,
            m.Extension,
        )
    },
    renames={m.Extension: {"kind": "extension"}},
)


_json = JsonReader(CodecError)


_text_adapter = TypeAdapter(Text)


_components_adapter = TypeAdapter(ComponentsV2)


_classic_adapter = TypeAdapter(ClassicMessage)


_classic_row_adapter = TypeAdapter(ClassicRow)


_row_adapter = TypeAdapter(Row)


_overflow_adapter = TypeAdapter(OverflowMenu)


_section_adapter = TypeAdapter(Section)


_panel_adapter = TypeAdapter(Panel)


_collapsible_adapter = TypeAdapter(Collapsible)


_extension_adapter = TypeAdapter(Extension)


_leaf_adapters = {
    model.KIND: TypeAdapter(model)
    for model in (Link, Button, RoutedButton, Select, RoutedSelect, EntitySelect, Thumbnail, Gallery)
}


def _body_to_dict(body: ComponentsV2 | ClassicMessage) -> dict[str, Any]:
    match body:
        case ComponentsV2(children=children):
            return {"kind": ComponentsV2.KIND, "children": [_node_to_dict(child) for child in children]}
        case ClassicMessage(rows=rows):
            payload = _classic_adapter.dump_python(body, mode="json", exclude={"rows"})
            payload["rows"] = [{"controls": [_node_to_dict(control) for control in row.controls]} for row in rows]
            return {"kind": ClassicMessage.KIND, **payload}


def _body_from_dict(raw: JsonObject) -> ComponentsV2 | ClassicMessage:
    kind = _json.string(raw, "kind")
    match kind:
        case ComponentsV2.KIND:
            payload = {key: value for key, value in raw.items() if key != "kind"}
            payload["children"] = tuple(
                _node_from_dict(_json.require_object(child)) for child in _json.array(raw, "children")
            )
            return _json.validate(_components_adapter, payload)
        case ClassicMessage.KIND:
            payload = {key: value for key, value in raw.items() if key != "kind"}
            payload["rows"] = tuple(_row_from_dict(_json.require_object(row)) for row in _json.array(raw, "rows"))
            return _json.validate(_classic_adapter, payload)
        case _:
            msg = f"unknown scene body kind {kind!r}"
            raise CodecError(msg)


def _node_to_dict(node: Node | Link | PremiumButton | Button | RoutedButton) -> dict[str, Any]:
    match node:
        case Text():
            return {"kind": Text.KIND, **_text_adapter.dump_python(node, mode="json")}
        case Time() | ZonedTime() | File() | Separator() | PremiumButton():
            return {"kind": node.KIND, **node.model_dump(mode="json")}
        case Link() | Button() | RoutedButton() | Select() | RoutedSelect() | EntitySelect() | Thumbnail() | Gallery():
            return {"kind": node.KIND, **_leaf_adapters[node.KIND].dump_python(node, mode="json")}
        case Row(items=items):
            return {"kind": Row.KIND, "items": [_node_to_dict(item) for item in items]}
        case OverflowMenu(groups=groups):
            return {
                "kind": OverflowMenu.KIND,
                "groups": [
                    {
                        "items": [
                            {"control": _node_to_dict(item.control), "description": item.description}
                            for item in group.items
                        ],
                        "label": group.label,
                    }
                    for group in groups
                ],
            }
        case Section(texts=texts, accessory=accessory):
            return {
                "kind": Section.KIND,
                "texts": [_node_to_dict(text) for text in texts],
                "accessory": _node_to_dict(accessory),
            }
        case Panel(children=children):
            payload = _panel_adapter.dump_python(node, mode="json", exclude={"children"})
            payload["children"] = [_node_to_dict(child) for child in children]
            return {"kind": Panel.KIND, **payload}
        case Collapsible(items=items):
            payload = _collapsible_adapter.dump_python(node, mode="json", exclude={"items": {"__all__": {"children"}}})
            for item, encoded in zip(items, payload["items"], strict=True):
                encoded["children"] = [_node_to_dict(child) for child in item.children]
            return {"kind": Collapsible.KIND, **payload}
        case Extension(kind=kind, payload=payload):
            # Round-trip through json now so errors point at planning rather than a remote renderer.
            try:
                normalized = json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=False))
            except (TypeError, ValueError) as error:
                msg = f"extension {kind!r} payload is not JSON serializable"
                raise CodecError(msg) from error
            data = _extension_adapter.dump_python(node, mode="json", exclude={"payload"})
            data["payload"] = normalized
            data["extension"] = data.pop("kind")
            return {"kind": Extension.KIND, **data}


def _row_from_dict(raw: JsonObject) -> ClassicRow:
    payload = dict(raw)
    payload["controls"] = tuple(
        _node_from_dict(_json.require_object(control)) for control in _json.array(raw, "controls")
    )
    return _json.validate(_classic_row_adapter, payload)


def _node_from_dict(
    raw: JsonObject,
) -> Node | Link | PremiumButton | Button | RoutedButton:
    kind = _json.string(raw, "kind")
    match kind:
        case Text.KIND:
            return _json.validate(_text_adapter, {key: value for key, value in raw.items() if key != "kind"})
        case Time.KIND:
            return _model_node_from_dict(Time, raw)
        case ZonedTime.KIND:
            return _model_node_from_dict(ZonedTime, raw)
        case File.KIND:
            return _model_node_from_dict(File, raw)
        case Separator.KIND:
            return _model_node_from_dict(Separator, raw)
        case Link.KIND | Button.KIND | RoutedButton.KIND | Select.KIND | RoutedSelect.KIND | EntitySelect.KIND:
            return _leaf_node_from_dict(kind, raw)
        case PremiumButton.KIND:
            return _model_node_from_dict(PremiumButton, raw)
        case Row.KIND:
            payload = {key: value for key, value in raw.items() if key != "kind"}
            payload["items"] = tuple(_node_from_dict(_json.require_object(item)) for item in _json.array(raw, "items"))
            return _json.validate(_row_adapter, payload)
        case OverflowMenu.KIND:
            payload = {key: value for key, value in raw.items() if key != "kind"}
            payload["groups"] = tuple(
                {
                    **group,
                    "items": tuple(
                        {**item, "control": _node_from_dict(_json.require_object(item.get("control")))}
                        for item in map(_json.require_object, _json.array(group, "items"))
                    ),
                }
                for group in map(_json.require_object, _json.array(raw, "groups"))
            )
            return _json.validate(_overflow_adapter, payload)
        case Thumbnail.KIND | Gallery.KIND:
            return _leaf_node_from_dict(kind, raw)
        case Section.KIND:
            payload = {key: value for key, value in raw.items() if key != "kind"}
            payload["texts"] = tuple(_node_from_dict(_json.require_object(text)) for text in _json.array(raw, "texts"))
            payload["accessory"] = _node_from_dict(_json.require_object(raw.get("accessory")))
            return _json.validate(_section_adapter, payload)
        case Panel.KIND:
            payload = {key: value for key, value in raw.items() if key != "kind"}
            payload["children"] = tuple(
                _node_from_dict(_json.require_object(child)) for child in _json.array(raw, "children")
            )
            return _json.validate(_panel_adapter, payload)
        case Collapsible.KIND:
            payload = {key: value for key, value in raw.items() if key != "kind"}
            payload["items"] = tuple(
                {
                    **item,
                    "children": tuple(
                        _node_from_dict(_json.require_object(child)) for child in _json.array(item, "children")
                    ),
                }
                for item in map(_json.require_object, _json.array(raw, "items"))
            )
            return _json.validate(_collapsible_adapter, payload)
        case Extension.KIND:
            payload = {key: value for key, value in raw.items() if key not in {"kind", "extension"}}
            payload["kind"] = _json.string(raw, "extension")
            return _json.validate(_extension_adapter, payload)
        case _:
            msg = f"unknown scene node kind {kind!r}"
            raise CodecError(msg)


def _model_node_from_dict[NodeT: BaseModel](model: type[NodeT], raw: JsonObject) -> NodeT:
    try:
        return model.model_validate({key: value for key, value in raw.items() if key != "kind"})
    except ValidationError as error:
        raise CodecError(str(error)) from error


def _leaf_node_from_dict(kind: str, raw: JsonObject) -> Node:
    return _json.validate(_leaf_adapters[kind], {key: value for key, value in raw.items() if key != "kind"})


DIALECT = SceneDialect[ComponentsV2 | ClassicMessage].from_schema("discord", m, SCHEMA, _body_to_dict, _body_from_dict)
