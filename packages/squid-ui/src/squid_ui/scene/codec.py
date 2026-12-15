"""Scene wire encoding and JSON schemas, extended by target packages."""

import hashlib
import json
import math
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any, ClassVar, Self, cast

from pydantic import TypeAdapter, ValidationError

from squid_ui.errors import SquidUiError
from squid_ui.scene.model import Asset, Body, Pager, Scene

type JsonObject = Mapping[str, object]
type JsonArray = list[object]

_SCENE_FIELDS = ("protocol", "target", "target_version", "body", "assets", "pagers")


class JsonReader:
    """Read decoded JSON fields using the owning codec's error type."""

    def __init__(self, error: Callable[[str], Exception]) -> None:
        self.error = error

    def validate[ValueT](self, adapter: TypeAdapter[ValueT], payload: JsonObject) -> ValueT:
        """Decode a closed scene record using the dialect's error type."""
        try:
            return adapter.validate_python(payload, extra="forbid")
        except ValidationError as error:
            raise self.error(str(error)) from error

    def require_object(self, value: object, *, name: str | None = None) -> JsonObject:
        """Copy a decoded dict after checking string keys."""
        message = "expected an object" if name is None else f"{name} must be an object"
        if not isinstance(value, dict):
            raise self.error(message)
        narrowed: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                msg = f"{message}; object keys must be strings"
                raise self.error(msg)
            narrowed[key] = item
        return narrowed

    def array(self, raw: JsonObject, key: str) -> JsonArray:
        value = raw.get(key)
        if not isinstance(value, list):
            msg = f"{key} must be an array"
            raise self.error(msg)
        return value

    def array_value(self, value: object, message: str) -> JsonArray:
        if not isinstance(value, list):
            raise self.error(message)
        return value

    def string(self, raw: JsonObject, key: str) -> str:
        value = raw.get(key)
        if not isinstance(value, str):
            msg = f"{key} must be a string"
            raise self.error(msg)
        return value

    def optional_string(self, raw: JsonObject, key: str) -> str | None:
        value = raw.get(key)
        if value is not None and not isinstance(value, str):
            msg = f"{key} must be a string or null"
            raise self.error(msg)
        return value

    def integer(self, raw: JsonObject, key: str) -> int:
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            msg = f"{key} must be an integer"
            raise self.error(msg)
        return value

    def optional_integer(self, raw: JsonObject, key: str) -> int | None:
        value = raw.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            msg = f"{key} must be an integer or null"
            raise self.error(msg)
        return value

    def boolean(self, raw: JsonObject, key: str, *, default: bool | None = None) -> bool:
        value = raw.get(key, default)
        if not isinstance(value, bool):
            msg = f"{key} must be a boolean"
            raise self.error(msg)
        return value

    def string_array(self, raw: JsonObject, key: str) -> list[str]:
        value = raw.get(key)
        if not isinstance(value, list):
            msg = f"{key} must be an array of strings"
            raise self.error(msg)
        strings: list[str] = []
        for item in value:
            if not isinstance(item, str):
                msg = f"{key} must be an array of strings"
                raise self.error(msg)
            strings.append(item)
        return strings


@dataclass(frozen=True, slots=True)
class SceneSchema[BodyT: Body = Body]:
    """JSON schema declarations for one target's scene vocabulary."""

    tagged: tuple[tuple[type, str, str], ...]
    bodies: tuple[type[BodyT], ...]
    plain: tuple[tuple[str, Any], ...] = ()
    required: Mapping[type, tuple[str, ...]] = field(default_factory=dict)
    unions: Mapping[str, tuple[type, ...]] = field(default_factory=dict)
    renames: Mapping[type, Mapping[str, str]] = field(default_factory=dict)

    def fragment(self) -> dict[str, Any]:
        definitions: dict[str, Any] = {}
        tagged: dict[str, Any] = {}
        for model, name, kind in self.tagged:
            generated = TypeAdapter(model).json_schema(ref_template="#/$defs/{model}")
            definitions.update(generated.pop("$defs", {}))
            if "$ref" in generated:
                generated = definitions[model.__name__]
            properties = dict(generated["properties"])
            for old, new in self.renames.get(model, {}).items():
                properties[new] = properties.pop(old)
            contract = {
                "type": "object",
                "additionalProperties": False,
                "properties": {"kind": {"const": kind}, **properties},
                "required": ["kind", *properties],
            }
            definitions[name] = contract
            tagged[model.__name__] = contract
        definitions.update(tagged)
        for name, model in self.plain:
            generated = TypeAdapter(model).json_schema(ref_template="#/$defs/{model}")
            definitions.update(generated.pop("$defs", {}))
            definitions[name] = generated
        definitions.update(tagged)
        for model, required in self.required.items():
            definition = definitions[model.__name__]
            definition["additionalProperties"] = False
            definition["required"] = list(required)
        for name, model in self.plain:
            if isinstance(model, type) and model in self.required:
                definitions[name] = definitions[model.__name__]
        definitions.update(
            {
                name: {"oneOf": [{"$ref": f"#/$defs/{model.__name__}"} for model in models]}
                for name, models in self.unions.items()
            }
        )
        return {"$defs": definitions, "bodies": [model.__name__ for model in self.bodies]}

    @staticmethod
    def envelope(fragments: tuple[dict[str, Any], ...]) -> dict[str, Any]:
        definitions: dict[str, Any] = {}
        bodies: list[str] = []
        for fragment in fragments:
            for name, definition in deepcopy(fragment["$defs"]).items():
                if name in definitions and definitions[name] != definition:
                    message = f"scene schema definition {name!r} has conflicting declarations"
                    raise ValueError(message)
                definitions[name] = definition
            bodies.extend(fragment["bodies"])
        for name, model in (("asset", Asset), ("pager", Pager)):
            generated = TypeAdapter(model).json_schema(ref_template="#/$defs/{model}")
            definitions.update(generated.pop("$defs", {}))
            definitions[name] = generated
        definitions["body"] = {"oneOf": [{"$ref": f"#/$defs/{name}"} for name in bodies]} if bodies else {"not": {}}
        return {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://redstone-squid.github.io/Redstone-Squid/schema/scene-v1.schema.json",
            "title": "squid-ui resolved scene protocol 1",
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "protocol": {"const": 1},
                "target": {"type": "string"},
                "target_version": {"type": "integer", "minimum": 0},
                "body": {"$ref": "#/$defs/body"},
                "assets": {"type": "array", "items": {"$ref": "#/$defs/asset"}},
                "pagers": {"type": "array", "items": {"$ref": "#/$defs/pager"}},
            },
            "required": list(_SCENE_FIELDS),
            "$defs": definitions,
        }


class CodecError(SquidUiError, ValueError):
    """A scene payload is malformed or its body codec is unavailable."""


@dataclass(frozen=True, slots=True)
class SceneDialect[BodyT: Body]:
    """Wire encoding and schema declarations owned by one target vocabulary."""

    id: str
    bodies: tuple[type[BodyT], ...]
    encode: Callable[[BodyT], dict[str, Any]]
    decode: Callable[[JsonObject], BodyT]
    schema: Callable[[], dict[str, Any]]
    query_types: Mapping[str, type] = field(default_factory=dict)

    @classmethod
    def from_schema(
        cls,
        dialect_id: str,
        model: ModuleType,
        schema: SceneSchema[BodyT],
        encode: Callable[[BodyT], dict[str, Any]],
        decode: Callable[[JsonObject], BodyT],
    ) -> Self:
        """Register the schema's body types and expose its model module to scene selectors."""
        query_types = {
            f"scene.{name}": value
            for name, value in vars(model).items()
            if isinstance(value, type) and value.__module__ == model.__name__
        }
        return cls(dialect_id, schema.bodies, encode, decode, schema.fragment, query_types)


_json = JsonReader(CodecError)


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        message = f"non-finite JSON number {value}"
        raise ValueError(message)
    return number


class Codec:
    """Encode protocol 1 using explicitly imported target scene vocabularies.

    Import a target's scene module before decoding its bodies or exporting its
    schema. Registering a target never imports other targets or changes the core
    envelope. Fingerprints include declared assets and pagers, but exclude bytes
    and process-local callbacks.
    """

    protocol = 1
    _dialects: ClassVar[dict[str, SceneDialect[Any]]] = {}
    _bodies: ClassVar[dict[str, SceneDialect[Any]]] = {}

    @classmethod
    def register[B: Body](cls, dialect: SceneDialect[B]) -> None:
        """Register a target vocabulary, rejecting ambiguous IDs and body tags."""
        if dialect.id in cls._dialects:
            if cls._dialects[dialect.id] is dialect:
                return
            message = f"scene dialect {dialect.id!r} is already registered"
            raise ValueError(message)
        kinds = [body.KIND for body in dialect.bodies]
        if len(kinds) != len(set(kinds)) or any(kind in cls._bodies for kind in kinds):
            message = f"scene dialect {dialect.id!r} reuses a body kind"
            raise ValueError(message)
        query_types = cls.query_types()
        if any(name in query_types and query_types[name] is not kind for name, kind in dialect.query_types.items()):
            message = f"scene dialect {dialect.id!r} reuses a selector type name"
            raise ValueError(message)
        erased = cast(SceneDialect[Any], dialect)
        cls._dialects[dialect.id] = erased
        cls._bodies.update((kind, erased) for kind in kinds)

    @classmethod
    def query_types(cls) -> dict[str, type]:
        return {name: kind for dialect in cls._dialects.values() for name, kind in dialect.query_types.items()}

    @classmethod
    def schema(cls) -> dict[str, Any]:
        """Return an isolated JSON Schema for the registered target vocabularies."""
        return SceneSchema.envelope(tuple(dialect.schema() for _, dialect in sorted(cls._dialects.items())))

    @classmethod
    def schema_json(cls, *, indent: int | None = None) -> str:
        return json.dumps(
            cls.schema(), sort_keys=True, indent=indent, separators=(",", ":") if indent is None else None
        )

    @classmethod
    def dumps(cls, scene: Scene[Any]) -> str:
        return json.dumps(cls.to_dict(scene), ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @classmethod
    def loads(cls, payload: str) -> Scene:
        try:
            raw = json.loads(payload, parse_float=_finite_float, parse_constant=_finite_float)
        except (ValueError, RecursionError) as error:
            raise CodecError(str(error)) from error
        if not isinstance(raw, dict):
            message = "scene must be a JSON object"
            raise CodecError(message)
        return cls.from_dict(raw)

    @classmethod
    def fingerprint(cls, scene: Scene[Any]) -> str:
        return hashlib.blake2s(cls.dumps(scene).encode(), digest_size=16).hexdigest()

    @classmethod
    def to_dict(cls, scene: Scene[Any]) -> dict[str, Any]:
        if scene.protocol != cls.protocol:
            message = f"unsupported scene protocol {scene.protocol}"
            raise CodecError(message)
        dialect = cls._bodies.get(scene.body.KIND)
        if dialect is None or type(scene.body) not in dialect.bodies:
            message = f"unregistered scene body {type(scene.body).__name__!r}"
            raise CodecError(message)
        return {
            "protocol": scene.protocol,
            "target": scene.target,
            "target_version": scene.target_version,
            "body": dialect.encode(scene.body),
            "assets": [asset.model_dump(mode="json") for asset in scene.assets],
            "pagers": [pager.model_dump(mode="json") for pager in scene.pagers],
        }

    @classmethod
    def from_dict(cls, raw: JsonObject) -> Scene:
        protocol = _json.integer(raw, "protocol")
        if protocol != cls.protocol:
            message = f"unsupported scene protocol {protocol}"
            raise CodecError(message)
        if unexpected := set(raw).difference(_SCENE_FIELDS):
            message = f"unknown scene field {next(iter(unexpected))!r}"
            raise CodecError(message)
        assets = _json.array(raw, "assets")
        pagers = _json.array(raw, "pagers")
        try:
            declared_assets = tuple(Asset.model_validate(_json.require_object(asset)) for asset in assets)
            declared_pagers = tuple(Pager.model_validate(_json.require_object(pager)) for pager in pagers)
        except ValidationError as error:
            raise CodecError(str(error)) from error
        body = _json.require_object(raw.get("body"))
        kind = _json.string(body, "kind")
        dialect = cls._bodies.get(kind)
        if dialect is None:
            message = f"unknown scene body kind {kind!r}"
            raise CodecError(message)
        try:
            decoded = dialect.decode(body)
        except RecursionError as error:
            message = "scene body is nested too deeply"
            raise CodecError(message) from error
        return Scene(
            protocol,
            _json.string(raw, "target"),
            _json.integer(raw, "target_version"),
            decoded,
            declared_assets,
            declared_pagers,
        )
