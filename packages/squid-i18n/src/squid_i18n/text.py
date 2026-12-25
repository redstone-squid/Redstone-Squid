"""Deferred text with literal bindings and one shared Markdown source syntax.

Text is independent of its eventual destination. Translations resolve for the reader
before their authored formatting is parsed; captured values remain separate nodes.
"""

import re
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from string import Formatter
from string.templatelib import Template
from types import MappingProxyType
from typing import Literal, LiteralString, Protocol, Self, override, runtime_checkable

from squid_i18n import runtime, tree
from squid_i18n.compiler import Declaration, compile_template
from squid_i18n.errors import DeclarationError
from squid_i18n.expressions import DEVELOPER_OPTIONS, DateTimeExpression, NumberExpression, capture_number

_CUSTOM_EMOJI = re.compile(r"<(?P<animated>a?):(?P<name>\w+):(?P<id>\d+)>")

type SourceFormat = Literal["plain", "markdown"]


class Markup(StrEnum):
    """Encoding of serialized scene content, never an authored text dialect."""

    PLAIN = "plain"
    MARKDOWN = "markdown"
    DISCORD_MARKDOWN = "discord-markdown"


@dataclass(frozen=True, slots=True)
class Localization:
    """An immutable catalog snapshot for a reader and its English fallback."""

    locale: str | None = None
    resources: tuple[str, ...] = ()
    source_resources: tuple[str, ...] = ()


NEUTRAL = Localization()
_CURRENT_LOCALIZATION: ContextVar[Localization] = ContextVar("squid_i18n_localization", default=NEUTRAL)


def current_localization() -> Localization:
    """Return the localization active in the current context."""
    return _CURRENT_LOCALIZATION.get()


@contextmanager
def localization_scope(localization: Localization) -> Generator[None]:
    """Make ``localization`` current until the ``with`` block exits."""
    token = _CURRENT_LOCALIZATION.set(localization)
    try:
        yield
    finally:
        _CURRENT_LOCALIZATION.reset(token)


def _binding_key(value: object) -> tuple[object, ...]:
    # Fluent distinguishes True from 1, signed zero, and local representations
    # of the same instant. Python's numeric and datetime equality erase these.
    if isinstance(value, NumberExpression | DateTimeExpression):
        return type(value), _binding_key(value.value), value.options
    if isinstance(value, datetime):
        return type(value), value.replace(tzinfo=None), value.fold, value.tzinfo, value.tzname()
    if isinstance(value, float):
        return type(value), value.hex()
    if isinstance(value, Decimal):
        return type(value), value.as_tuple()
    return type(value), value


@dataclass(frozen=True, slots=True, eq=False)
class _Translation:
    declaration: Declaration
    bindings: tuple[tuple[str, object], ...]
    markdown: bool
    selected_attribute: str | None = None

    def _identity(self) -> tuple[object, ...]:
        # Bindings always follow the declaration's slot order.
        values = tuple(_binding_key(value) for _, value in self.bindings)
        return self.declaration, values, self.markdown, self.selected_attribute

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _Translation):
            return NotImplemented
        return self._identity() == other._identity()

    @override
    def __hash__(self) -> int:
        return hash(self._identity())


@dataclass(frozen=True, slots=True)
class _Markdown:
    parts: tuple[str | Text, ...]


type InlineStyle = Literal["strong", "em", "u", "s", "spoiler", "subtext"]


@dataclass(frozen=True, slots=True)
class _Style:
    style: InlineStyle
    child: Text


class TextColor(StrEnum):
    """Text colours for code blocks, named as Discord shows them."""

    GRAY = "gray"
    RED = "red"
    GREEN = "green"
    YELLOW = "yellow"
    BLUE = "blue"
    PINK = "pink"
    CYAN = "cyan"
    WHITE = "white"


class TextBackground(StrEnum):
    """Background colours for code blocks. Discord's differ from its text colours."""

    DARK_BLUE = "dark-blue"
    ORANGE = "orange"
    MARBLE_BLUE = "marble-blue"
    TURQUOISE = "turquoise"
    GRAY = "gray"
    INDIGO = "indigo"
    LIGHT_GRAY = "light-gray"
    WHITE = "white"


@dataclass(frozen=True, slots=True)
class _Colored:
    child: Text
    color: TextColor | None
    background: TextBackground | None


@dataclass(frozen=True, slots=True)
class _Restyled:
    """Styling applied after translation. Flags are separate because patterns have no stable identity."""

    child: Text
    pattern: str
    flags: int
    style: InlineStyle


@dataclass(frozen=True, slots=True)
class _Link:
    label: Text
    destination: str


@dataclass(frozen=True, slots=True)
class _Code:
    child: Text


@dataclass(frozen=True, slots=True)
class _Mention:
    kind: Literal["user", "role", "channel"]
    identifier: int


@dataclass(frozen=True, slots=True)
class _Command:
    name: str
    identifier: int


type TimestampStyle = Literal["t", "T", "d", "D", "f", "F", "s", "S", "R"]
_TIMESTAMP_STYLES = frozenset(("t", "T", "d", "D", "f", "F", "s", "S", "R"))


@dataclass(frozen=True, slots=True)
class _Timestamp:
    iso: str
    unix: int
    style: TimestampStyle


@dataclass(frozen=True, slots=True)
class _Emoji:
    name: str
    identifier: int
    animated: bool


@dataclass(frozen=True, slots=True)
class _DiscordMarkup:
    content: str


type _Part = (
    str
    | _Translation
    | _Markdown
    | _Style
    | _Colored
    | _Restyled
    | _Link
    | _Code
    | _Mention
    | _Command
    | _Emoji
    | _DiscordMarkup
    | _Timestamp
)


class Text:
    """Immutable, composable text from a literal string or template.

    Template strings stay literal; embedded Text retains its structure and deferred
    translations. Use md for Markdown or tr for a translated message.
    """

    __slots__ = ("_parts",)

    _parts: tuple[_Part, ...]

    def __new__(cls, value: TextLike, /) -> Self:
        if isinstance(value, cls):
            return value
        return object.__new__(cls)

    def __init__(self, value: TextLike, /) -> None:
        if value is self:
            return
        if isinstance(value, Text):
            parts = value._parts
        elif isinstance(value, str):
            parts = (str.__str__(value),)
        elif isinstance(value, Template):
            captured: list[_Part] = []
            for string, slot in zip(value.strings, value.interpolations, strict=False):
                captured.append(string)
                captured.extend(_capture(slot.value, slot.conversion, slot.format_spec)._parts)
            captured.append(value.strings[-1])
            parts = tuple(captured)
        else:
            msg = "Text requires a string, Template, or Text"
            raise TypeError(msg)
        object.__setattr__(self, "_parts", parts)

    @classmethod
    def _from_parts(cls, parts: tuple[_Part, ...]) -> Self:
        text = object.__new__(cls)
        object.__setattr__(text, "_parts", parts)
        return text

    @override
    def __setattr__(self, name: str, value: object) -> None:
        msg = "Text is immutable"
        raise AttributeError(msg)

    @override
    def __delattr__(self, name: str) -> None:
        msg = "Text is immutable"
        raise AttributeError(msg)

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Text) or type(self) is not type(other):
            return NotImplemented
        return self._parts == other._parts

    @override
    def __hash__(self) -> int:
        return hash((self._parts,))

    @override
    def __repr__(self) -> str:
        return f"{type(self).__qualname__}(_parts={self._parts!r})"

    @override
    def __reduce__(self) -> tuple[Callable[[tuple[_Part, ...]], Self], tuple[tuple[_Part, ...]]]:
        return self._from_parts, (self._parts,)

    def structural_key(self) -> tuple[object, ...]:
        """Return unresolved parts for recursive content fingerprinting, without rendering.

        Parts may contain dataclasses, mappings, and nested Text. This is an in-memory
        description of the authored structure, not a serialized format or a hashable key.
        """
        return self._parts

    def has_comparable_bindings(self) -> bool:
        """Whether equal text resolves identically in the same catalog."""

        def stable(value: object) -> bool:
            if isinstance(value, NumberExpression | DateTimeExpression):
                value = value.value
            return type(value) in (str, int, bool, float, Decimal, date, datetime, type(None)) or (
                type(value) is Text and value.has_comparable_bindings()
            )

        for part in self._parts:
            match part:
                case _Translation():
                    if not all(stable(value) for _, value in part.bindings):
                        return False
                case _Markdown():
                    if not all(stable(value) for value in part.parts):
                        return False
                case _Style(child=child) | _Colored(child=child) | _Restyled(child=child) | _Code(child=child):
                    if not stable(child):
                        return False
                case _Link(label=child, destination=url):
                    if not stable(child) or type(url) is not str:
                        return False
                case str() if type(part) is str:
                    pass
                case (
                    _Mention(identifier=identifier) | _Command(identifier=identifier) | _Emoji(identifier=identifier)
                ) if type(identifier) is int:
                    pass
                case _DiscordMarkup(content=content) if type(content) is str:
                    pass
                case _Timestamp():
                    pass
                case _:
                    return False
        return True

    def __bool__(self) -> bool:
        """Empty literal text is false; structured text stays unevaluated."""
        return any(self._parts)

    def __add__(self, other: TextLike) -> Text:
        return Text._from_parts(self._parts + Text(other)._parts)

    def __radd__(self, other: TextLike) -> Text:
        return Text._from_parts(Text(other)._parts + self._parts)

    @staticmethod
    def join(separator: TextLike, parts: Iterable[TextLike]) -> Text:
        separator = Text(separator)
        result: list[_Part] = []
        for index, part in enumerate(parts):
            if index:
                result.extend(separator._parts)
            result.extend(Text(part)._parts)
        return Text._from_parts(tuple(result))

    @property
    def declaration(self) -> Declaration | None:
        """The declaration for a standalone translation, if this text is one."""
        part = self._parts[0] if len(self._parts) == 1 else None
        return part.declaration if isinstance(part, _Translation) else None

    @property
    def bindings(self) -> Mapping[str, object]:
        part = self._parts[0] if len(self._parts) == 1 else None
        return MappingProxyType(dict(part.bindings) if isinstance(part, _Translation) else {})

    def attribute(self, name: LiteralString) -> Text:
        part = self._parts[0] if len(self._parts) == 1 else None
        if not isinstance(part, _Translation) or name not in part.declaration.attributes:
            msg = f"Unknown attribute: {name}"
            raise DeclarationError(msg)
        return Text._from_parts((replace(part, selected_attribute=name),))

    def document(self, localization: Localization) -> _Document:
        """Translate and parse this text into a document for ``localization``."""
        nodes: list[tree.Node] = []
        for part in self._parts:
            match part:
                case str():
                    nodes.append(tree.literal(part))
                case _Translation():
                    nodes.extend(runtime.render_message(part, localization).nodes)
                case _Markdown():
                    nodes.extend(
                        tree.parse(
                            [
                                item
                                if isinstance(item, str)
                                else tree.Node("sequence", children=item.document(localization).nodes)
                                for item in part.parts
                            ]
                        )
                    )
                case _Style():
                    nodes.append(replace(_style_node(part.style), children=part.child.document(localization).nodes))
                case _Colored():
                    chosen = (("color", part.color), ("background", part.background))
                    nodes.append(
                        tree.Node(
                            "colored",
                            children=part.child.document(localization).nodes,
                            attrs=tuple((name, value.value) for name, value in chosen if value is not None),
                        )
                    )
                case _Restyled():
                    pattern = re.compile(part.pattern, part.flags)
                    nodes.extend(
                        tree.restyle(part.child.document(localization).nodes, pattern, _style_node(part.style))
                    )
                case _Link():
                    nodes.append(
                        tree.Node(
                            "link",
                            children=part.label.document(localization).nodes,
                            tag="a",
                            attrs=(("href", part.destination),),
                        )
                    )
                case _Code():
                    nodes.append(tree.Node("code_inline", part.child.document(localization).plain(), tag="code"))
                case _Mention():
                    nodes.append(tree.Node("mention", str(part.identifier), attrs=(("kind", part.kind),)))
                case _Command():
                    nodes.append(tree.Node("command", part.name, attrs=(("id", str(part.identifier)),)))
                case _Emoji():
                    nodes.append(
                        tree.Node(
                            "emoji",
                            part.name,
                            attrs=(("id", str(part.identifier)), ("animated", "a" if part.animated else "")),
                        )
                    )
                case _DiscordMarkup():
                    nodes.append(tree.Node("discord_markup", part.content))
                case _Timestamp():
                    nodes.append(
                        tree.Node(
                            "timestamp",
                            part.iso,
                            attrs=(("unix", str(part.unix)), ("style", part.style)),
                        )
                    )
        return _Document(tuple(nodes))

    def resolve(self) -> str:
        return self.document(current_localization()).content

    @override
    def __str__(self) -> str:
        msg = "Text has no text until resolved in a localization"
        raise TypeError(msg)

    @override
    def __format__(self, format_spec: str) -> str:
        return str(self)


type TextLike = str | Template | Text
"""Authored text accepted at construction and rendering boundaries."""


@runtime_checkable
class TextValue(Protocol):
    def as_text(self) -> Text: ...


@dataclass(frozen=True, slots=True)
class _Document:
    """Resolved structure. Serialized views are derived, never stored alongside it."""

    nodes: tuple[tree.Node, ...]

    @property
    def markup(self) -> Markup:
        return Markup.MARKDOWN if any(tree.formatted(node) for node in self.nodes) else Markup.PLAIN

    @property
    def content(self) -> str:
        return self.plain() if self.markup is Markup.PLAIN else tree.markdown(self.nodes)

    def plain(self) -> str:
        return "".join(tree.plain(node) for node in self.nodes)


def tr(template: Template | LiteralString, /, *, key: LiteralString | None = None) -> Text:
    """Declare plain text with key= or an embedded Fluent identifier.

    Use !s for literal identifiers and !r for diagnostics. Unconverted numbers
    retain locale formatting.
    """
    return _translate(template, key, markdown=False)


def md_tr(template: Template | LiteralString, /, *, key: LiteralString | None = None) -> Text:
    """Declare Markdown parsed after translation, keeping captured values literal."""
    return _translate(template, key, markdown=True)


def _translate(template: Template | str, key: str | None, *, markdown: bool) -> Text:
    if isinstance(template, str):
        template = Template(template)
    if any(slot.format_spec for slot in template.interpolations):
        msg = "Use NUMBER or DATETIME instead of Python format specs"
        raise DeclarationError(msg)
    declaration = compile_template(
        template.strings,
        tuple(slot.expression for slot in template.interpolations),
        key,
        conversions=tuple(slot.conversion for slot in template.interpolations),
    )
    bindings: dict[str, object] = {}
    for slot, captured in zip(declaration.slots, template.interpolations, strict=True):
        value = captured.value
        if slot.function == "NUMBER" and not isinstance(value, NumberExpression):
            msg = "NUMBER must be the squid_i18n constructor"
            raise DeclarationError(msg)
        if slot.function == "DATETIME" and not isinstance(value, DateTimeExpression):
            msg = "DATETIME must be the squid_i18n constructor"
            raise DeclarationError(msg)
        if isinstance(value, NumberExpression | DateTimeExpression):
            if slot.function is None:
                msg = "Call NUMBER or DATETIME directly in the declaration so extraction sees its options"
                raise DeclarationError(msg)
            developer = tuple(
                (key, option)
                for key, option in value.options
                if key in DEVELOPER_OPTIONS and (key, option) != ("style", "decimal")
            )
            value = (
                replace(value, options=developer) if developer or isinstance(value, DateTimeExpression) else value.value
            )
        if captured.conversion:
            value = Formatter().convert_field(value, captured.conversion)
        elif type(value) is not str and not isinstance(value, Text | NumberExpression | DateTimeExpression):
            # Capture live objects once, leaving only locale-aware formatting
            # and nested translations for the reader's catalog.
            if isinstance(value, Template | datetime | TextValue):
                value = _capture(value)
            elif isinstance(value, int | float | Decimal):
                value = capture_number(value)
            elif isinstance(value, date):
                if type(value) is not date:
                    value = date.fromordinal(value.toordinal())
            else:
                value = str(value)
        if slot.name in bindings and _binding_key(bindings[slot.name]) != _binding_key(value):
            msg = f"Conflicting captured values for {slot.name}"
            raise DeclarationError(msg)
        bindings[slot.name] = value
    return Text._from_parts((_Translation(declaration, tuple(bindings.items()), markdown),))


def plain(value: object) -> Text:
    """Capture literal text, or a template whose bindings remain deferred."""
    if isinstance(value, str | Template):
        return Text(value)
    return Text(value.isoformat() if isinstance(value, datetime) else str(value))


def _capture(value: object, conversion: str | None = None, spec: str = "") -> Text:
    if isinstance(value, TextValue):
        value = value.as_text()
    if isinstance(value, datetime):
        value = timestamp_text(value)
    if isinstance(value, Text):
        if conversion or spec:
            msg = "Format a Python value before constructing Text; Text stays deferred"
            raise TypeError(msg)
        return value
    if conversion:
        value = Formatter().convert_field(value, conversion)
    return plain(format(value, spec) if spec else value)


def md(value: str | Template, /, **values: object) -> Text:
    """Capture a complete Markdown fragment; interpolated strings remain literal."""
    parts: list[str | Text] = []
    if isinstance(value, Template):
        if values:
            msg = "template strings already contain their bindings"
            raise TypeError(msg)
        for string, slot in zip(value.strings, value.interpolations, strict=False):
            parts.extend((string, _capture(slot.value, slot.conversion, slot.format_spec)))
        parts.append(value.strings[-1])
    elif values:
        for literal, name, spec, conversion in Formatter().parse(value):
            parts.append(literal)
            if name is not None:
                parts.append(_capture(values[name], conversion, spec or ""))
    else:
        parts.append(value)
    return Text._from_parts((_Markdown(tuple(parts)),))


# A spoiler has no HTML element; targets that cannot hide it refuse it.
_STYLE_TAGS = {"strong": "strong", "em": "em", "u": "u", "s": "s", "spoiler": "", "subtext": "small"}
# Subtext has no inline delimiter; Markdown output marks its lines instead.
_STYLE_MARKUP = {"strong": "**", "em": "*", "u": "__", "s": "~~", "spoiler": "||", "subtext": ""}


def _style_node(style: InlineStyle) -> tree.Node:
    return tree.Node(style, tag=_STYLE_TAGS[style], markup=_STYLE_MARKUP[style])


def source_text(value: TextLike, *, format: SourceFormat | None = None) -> str:
    """Render English source independently of the reader; format='plain' removes styling."""
    localization = current_localization()
    resolved = Text(value).document(Localization("en", source_resources=localization.source_resources))
    if format == "plain":
        return resolved.plain()
    return tree.markdown(resolved.nodes) if format == "markdown" else resolved.content


class _SceneText(Protocol):
    @property
    def content(self) -> str: ...

    @property
    def markup(self) -> Markup: ...


def discord_text(value: _Document | _SceneText, *, escape: Callable[[str], str] | None = None) -> str:
    """Serialize resolved structure, or an already encoded scene, for Discord."""
    if isinstance(value, _Document):
        return tree.markdown(value.nodes, discord=True, escape=escape)
    if value.markup is Markup.DISCORD_MARKDOWN:
        return value.content
    nodes = (tree.literal(value.content),) if value.markup is Markup.PLAIN else tree.parse([value.content])
    return tree.markdown(nodes, discord=True, escape=escape)


def strong(value: TextLike) -> Text:
    """Apply strong emphasis without interpreting the child as Markdown."""
    return Text._from_parts((_Style("strong", Text(value)),))


def emphasis(value: TextLike) -> Text:
    """Apply emphasis without interpreting the child as Markdown."""
    return Text._from_parts((_Style("em", Text(value)),))


def underline(value: TextLike) -> Text:
    """Underline the child where the target can; others show it in italics."""
    return Text._from_parts((_Style("u", Text(value)),))


def strikethrough(value: TextLike) -> Text:
    """Strike the child through, such as a time a newer record beat."""
    return Text._from_parts((_Style("s", Text(value)),))


def spoiler(value: TextLike) -> Text:
    """Hide the child until the reader reveals it.

    Discord shows `||x||`. Targets that cannot hide text refuse it instead of revealing it;
    plain and CommonMark source text show it.
    """
    return Text._from_parts((_Style("spoiler", Text(value)),))


def subtext(value: TextLike) -> Text:
    """Show the child as small text on lines of its own.

    Unlike `ui.note`, this works inside a single block such as a list entry. On Discord
    each of its lines starts with `-# `; text before or after it moves to its own line.
    """
    return Text._from_parts((_Style("subtext", Text(value)),))


def colored(value: TextLike, color: TextColor | None = None, *, background: TextBackground | None = None) -> Text:
    """Colour part of a code block, such as `ui.code(t"{ui.colored('-1', ui.TextColor.RED)}")`.

    Discord can only colour text inside code blocks, so colour anywhere else is an error.
    Some readers see no colours, such as on Slack, so the words must make sense without them.
    """
    if color is None and background is None:
        msg = "Colored text needs a color or a background"
        raise ValueError(msg)
    return Text._from_parts((_Colored(Text(value), color, background),))


def restyle(value: TextLike, pattern: re.Pattern[str], style: InlineStyle) -> Text:
    """Style the parts of the reader's translated text that match a pattern.

    Matching sees visible prose, including captured values, but not Markdown markers,
    code, links or mentions. A match cannot cross a line break or a change of formatting.
    """
    return Text._from_parts((_Restyled(Text(value), pattern.pattern, pattern.flags, style),))


def inline_code(value: TextLike) -> Text:
    """Display the child as literal code, with delimiters chosen during rendering."""
    return Text._from_parts((_Code(Text(value)),))


def text_link(label: TextLike, destination: str) -> Text:
    """Attach a safe link destination to a text label."""
    if not tree.valid_link(destination):
        msg = "Text links require a safe destination"
        raise ValueError(msg)
    return Text._from_parts((_Link(Text(label), destination),))


def mention(identifier: int, *, kind: Literal["user", "role", "channel"] = "user") -> Text:
    """Refer to a Discord entity; other destinations display its identifier."""
    if identifier <= 0 or kind not in ("user", "role", "channel"):
        msg = "A mention requires a positive identifier and a user, role, or channel kind"
        raise ValueError(msg)
    return Text._from_parts((_Mention(kind, identifier),))


def command_mention(name: str, identifier: int) -> Text:
    """Mention a slash command, such as "build submit", by the ID Discord assigned at sync.

    Discord shows a link that fills the reader's message box. Other targets show `/name` as code.
    """
    if identifier <= 0 or not name or name != " ".join(name.split()):
        msg = "A command mention requires a positive identifier and a space-separated name"
        raise ValueError(msg)
    return Text._from_parts((_Command(name, identifier),))


def emoji_text(value: str) -> Text:
    """Display an emoji written the way Discord stores it.

    A custom emoji such as `<:squid:123>` shows as its image on Discord and as `:squid:`
    elsewhere. Any other value, such as a Unicode emoji, is literal text.
    """
    match = _CUSTOM_EMOJI.fullmatch(value)
    if match is None:
        return Text(value)
    return Text._from_parts((_Emoji(match["name"], int(match["id"]), bool(match["animated"])),))


def discord_markup(value: str) -> Text:
    """Preserve markup from Discord, such as message content or a registered command mention.

    Discord receives `value` unchanged. Other destinations display it as literal text.
    Mentions can ping according to the message's allowed mentions.
    """
    return Text._from_parts((_DiscordMarkup(value),)) if value else Text("")


_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def unix_seconds(instant: datetime) -> int:
    """Return the whole Unix second containing an aware instant."""
    if instant.utcoffset() is None:
        message = "Unix timestamps require an aware datetime"
        raise ValueError(message)
    return (instant - _UNIX_EPOCH) // timedelta(seconds=1)


def timestamp_text(instant: datetime, *, style: TimestampStyle = "f") -> Text:
    """Return text that shows ``instant`` in each reader's timezone.

    ``style`` follows Discord's timestamp styles. Raises ``ValueError`` for a naive
    datetime or an unknown style.
    """
    if instant.tzinfo is None or instant.utcoffset() is None:
        msg = "timestamp interpolation requires an aware datetime"
        raise ValueError(msg)
    if style not in _TIMESTAMP_STYLES:
        msg = "Unknown timestamp style"
        raise ValueError(msg)
    return Text._from_parts((_Timestamp(instant.isoformat(), unix_seconds(instant), style),))
