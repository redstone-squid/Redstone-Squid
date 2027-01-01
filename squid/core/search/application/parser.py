"""Parse text, field comparisons, and Boolean search expressions."""

import re
from dataclasses import dataclass
from enum import StrEnum
from itertools import islice, pairwise
from typing import NoReturn

from squid.core.errors import ErrorCode, ValidationError
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY, FieldDefinition, FieldRegistry
from squid.core.search.domain.fields import tag_name_fields
from squid.core.search.domain.query import (
    BooleanExpression,
    BooleanOperator,
    BuildQuery,
    ComparisonOperator,
    FieldExpression,
    NotExpression,
    PresenceExpression,
    QueryClause,
    QueryExpression,
    RangeValue,
    RecordQuery,
    ScalarValue,
    SearchQuery,
    TextExpression,
    combine_clauses,
    query_leaves,
    replace_clause,
)
from squid.core.search.domain.scope import SearchScope
from squid.core.search.domain.text import DOOR_SIZE
from squid.core.tags.domain import TagSemanticKind
from squid.core.validation import FieldErrorCode, SimpleIssue


class QuerySyntaxError(ValidationError):
    """A query error with a zero-based character position and suggested field names."""

    def __init__(self, message: str, position: int, *, suggestions: tuple[str, ...] = ()) -> None:
        super().__init__(
            message,
            code=ErrorCode.INVALID_QUERY,
            issues=(SimpleIssue(field="q", code=FieldErrorCode.INVALID_VALUE),),
            public_context={"position": position, "suggestions": suggestions},
        )
        self.message = message
        self.position = position
        self.suggestions = suggestions


class _TokenKind(StrEnum):
    WORD = "word"
    PHRASE = "phrase"
    AND = "and"
    OR = "or"
    NOT = "not"
    COMMA = "comma"
    TO = "to"
    LEFT_PAREN = "left_paren"
    RIGHT_PAREN = "right_paren"
    LEFT_BRACKET = "left_bracket"
    RIGHT_BRACKET = "right_bracket"
    COLON = "colon"
    LESS_THAN = "less_than"
    LESS_THAN_OR_EQUAL = "less_than_or_equal"
    GREATER_THAN = "greater_than"
    GREATER_THAN_OR_EQUAL = "greater_than_or_equal"
    END = "end"


@dataclass(frozen=True, slots=True)
class _Token:
    kind: _TokenKind
    value: str
    position: int


_PUNCTUATION = {
    "(": _TokenKind.LEFT_PAREN,
    ")": _TokenKind.RIGHT_PAREN,
    "[": _TokenKind.LEFT_BRACKET,
    "]": _TokenKind.RIGHT_BRACKET,
    ":": _TokenKind.COLON,
}
_KEYWORDS = {kind.name: kind for kind in (_TokenKind.AND, _TokenKind.OR, _TokenKind.NOT, _TokenKind.TO)}
_UNSUPPORTED_MODIFIERS = frozenset("*?~^")
_WORD_BREAKS = frozenset('()[]:<>"*?~^')
# Normalized timestamps include colons in the time and optional UTC offset.
_TIMESTAMP_START = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:")
_RECORD_PREFIXES = (("fastest", "smallest"), ("smallest", "fastest"), ("fastest",), ("smallest",))
_FIELD_OPERATORS = frozenset(
    {
        _TokenKind.COLON,
        _TokenKind.LESS_THAN,
        _TokenKind.LESS_THAN_OR_EQUAL,
        _TokenKind.GREATER_THAN,
        _TokenKind.GREATER_THAN_OR_EQUAL,
    }
)


class SearchQueryParser:
    """Parse queries using registered fields and a small set of Lucene-style operators.

    Adjacent unquoted words form one free-text clause. Other adjacent clauses
    mean AND. NOT binds more tightly than AND, which binds more
    tightly than OR. Parentheses override that order. For example,
    `width:3 piston OR slime` means `(width:3 AND piston) OR slime`.

    Leading unquoted `smallest`, `fastest`, or their two-word combinations are
    shorthand for a criterion filter. Queries with an explicit criterion field
    retain their literal text. Quoting the leading word also keeps it literal.

    A lenient parser reads a query the grammar rejects as plain words instead of raising,
    for surfaces that don't teach the syntax.

    Parsing stores tokens on this instance; do not share it across threads.
    """

    def __init__(
        self,
        registry: FieldRegistry = DEFAULT_FIELD_REGISTRY,
        *,
        scope: SearchScope = SearchScope.ALL,
        max_length: int = 1_000,
        max_tokens: int = 100,
        max_nesting: int = 10,
        lenient: bool = False,
        group_text: bool = True,
    ) -> None:
        self.scope = scope
        self.lenient = lenient
        self.group_text = group_text
        self.registry = registry.for_scope(scope)
        self._registry = registry
        self._max_length = max_length
        self._max_tokens = max_tokens
        self._max_nesting = max_nesting
        self._tokens: tuple[_Token, ...] = ()
        self._index = 0

    def parse(self, source: str) -> SearchQuery:
        """Return the syntax tree and a normalized spelling of the query.

        Blank input returns an empty query. Invalid syntax, unknown fields, and
        unsupported operators raise QuerySyntaxError, unless the parser is lenient.
        Field values are converted using the registry before they enter the tree.
        """
        if len(source) > self._max_length:
            _fail(f"query exceeds {self._max_length} characters", self._max_length)
        if "\0" in source:
            # PostgreSQL text cannot hold one, even as a value to compare.
            _fail("queries cannot contain null characters", source.index("\0"))
        try:
            return self._parse(source)
        except QuerySyntaxError:
            if not self.lenient:
                raise
            return self.query(self._words(source))

    def _words(self, source: str) -> QueryExpression | None:
        """Match every word of `source` as text, ignoring the grammar's punctuation."""
        for character in _WORD_BREAKS | _UNSUPPORTED_MODIFIERS | {","}:
            source = source.replace(character, " ")
        # A quoted keyword stays a word when the query is rendered and parsed again.
        words = (TextExpression(word, phrase=word.upper() in _KEYWORDS) for word in source.split())
        return combine_clauses(BooleanOperator.AND, *islice(words, self._max_tokens))

    def _parse(self, source: str) -> SearchQuery:
        self._tokens = self._expand_record_prefix(self._tokenize(source))
        self._index = 0
        if self._peek().kind is _TokenKind.END:
            return self.query(None)
        expression = self._parse_or(nesting=0)
        trailing = self._peek()
        if trailing.kind is not _TokenKind.END:
            _fail(f"unexpected {trailing.value!r}", trailing.position)
        return self.query(expression)

    def query(self, expression: QueryExpression | None) -> SearchQuery:
        """Create a scoped query from an already parsed or edited expression."""
        normalized = self.render(expression) if expression is not None else ""
        match self.scope:
            case SearchScope.BUILDS:
                return BuildQuery(expression, normalized)
            case SearchScope.RECORDS:
                return RecordQuery(expression, normalized)
            case _:
                return SearchQuery(expression, normalized)

    def clauses(self, query: SearchQuery) -> tuple[QueryClause, ...]:
        """List the query's leaves with their query text and the query that removing each leaves."""
        expression = query.expression
        if expression is None:
            return ()
        return tuple(
            QueryClause(leaf, self.render(leaf), self.query(replace_clause(expression, path, None)).normalized)
            for path, leaf in query_leaves(expression)
        )

    def render(self, expression: QueryExpression) -> str:
        """Render a query so that parsing it preserves its meaning."""
        rendered = _render_expression(expression)
        first_word = rendered.partition(" ")[0].casefold()
        field = self.registry.resolve("criterion")
        if field is None or not any(first_word == prefix[0] for prefix in _RECORD_PREFIXES):
            return rendered
        pending = [expression]
        while pending:
            clause = pending.pop()
            if isinstance(clause, FieldExpression | PresenceExpression) and clause.field == field:
                return rendered
            if isinstance(clause, BooleanExpression):
                pending.extend(clause.operands)
            elif isinstance(clause, NotExpression):
                pending.append(clause.operand)
        # A leading literal can become shorthand when an explicit title filter is removed.
        return f"({rendered})"

    def _expand_record_prefix(self, tokens: tuple[_Token, ...]) -> tuple[_Token, ...]:
        field = self.registry.resolve("criterion")
        if field is None:
            return tokens
        for token, following in pairwise(tokens):
            if (
                token.kind is _TokenKind.WORD
                and (
                    following.kind in _FIELD_OPERATORS
                    or (following.kind is _TokenKind.WORD and following.value.casefold() == "is")
                )
                and self.registry.resolve(token.value) == field
            ):
                return tokens
        for prefix in _RECORD_PREFIXES:
            length = len(prefix)
            if (
                len(tokens) > length
                and all(
                    tokens[index].kind is _TokenKind.WORD and tokens[index].value.casefold() == word
                    for index, word in enumerate(prefix)
                )
                and tokens[length].kind not in _FIELD_OPERATORS
            ):
                position = tokens[0].position
                return (
                    _Token(_TokenKind.WORD, field.name, position),
                    _Token(_TokenKind.COLON, ":", position),
                    _Token(_TokenKind.WORD, "_".join(prefix), position),
                    *tokens[length:],
                )
        return tokens

    def _tokenize(self, source: str) -> tuple[_Token, ...]:
        tokens: list[_Token] = []
        index = 0
        in_list = in_range = False
        while index < len(source):
            character = source[index]
            if character.isspace():
                index += 1
                continue
            if character in _UNSUPPORTED_MODIFIERS:
                _fail(f"unsupported query modifier {character!r}", index)
            if len(tokens) >= self._max_tokens:
                _fail(f"query exceeds {self._max_tokens} tokens", index)
            if character == "," and in_list:
                tokens.append(_Token(_TokenKind.COMMA, character, index))
                index += 1
                continue
            if character == "(":
                in_list = (
                    len(tokens) >= 2
                    and tokens[-2].kind is _TokenKind.COLON
                    and tokens[-1].kind is _TokenKind.WORD
                    and tokens[-1].value.casefold() in {"any", "all"}
                    and tokens[-1].position + len(tokens[-1].value) == index
                )
            elif character == ")":
                in_list = False
            elif character in "[]":
                in_range = character == "["
            if character in _PUNCTUATION:
                tokens.append(_Token(_PUNCTUATION[character], character, index))
                index += 1
                continue
            if character in "<>":
                start = index
                index += 1
                inclusive = index < len(source) and source[index] == "="
                if inclusive:
                    index += 1
                kind = {
                    ("<", False): _TokenKind.LESS_THAN,
                    ("<", True): _TokenKind.LESS_THAN_OR_EQUAL,
                    (">", False): _TokenKind.GREATER_THAN,
                    (">", True): _TokenKind.GREATER_THAN_OR_EQUAL,
                }[(character, inclusive)]
                tokens.append(_Token(kind, source[start:index], start))
                continue
            if character == '"':
                start = index
                phrase, index = self._read_phrase(source, index)
                tokens.append(_Token(_TokenKind.PHRASE, phrase, start))
                continue
            start = index
            # A star is only valid inside a dimension, never as a wildcard.
            if (size := DOOR_SIZE.match(source, start)) and "*" in size[0]:
                index = size.end()
            timestamp = _TIMESTAMP_START.match(source, start) is not None
            while (
                index < len(source)
                and not source[index].isspace()
                and (source[index] not in _WORD_BREAKS or (timestamp and source[index] == ":"))
                and not (in_list and source[index] == ",")
            ):
                index += 1
            value = source[start:index]
            keyword = _KEYWORDS.get(value.upper())
            if keyword is _TokenKind.TO and not in_range:
                keyword = None
            tokens.append(_Token(keyword or _TokenKind.WORD, value, start))
        tokens.append(_Token(_TokenKind.END, "", len(source)))
        return tuple(tokens)

    @staticmethod
    def _read_phrase(source: str, start: int) -> tuple[str, int]:
        value: list[str] = []
        index = start + 1
        while index < len(source):
            character = source[index]
            if character == '"':
                return "".join(value), index + 1
            if character == "\\":
                index += 1
                if index >= len(source) or source[index] not in {'"', "\\"}:
                    _fail("only quotes and backslashes may be escaped", index - 1)
                character = source[index]
            value.append(character)
            index += 1
        return _fail("unterminated quoted phrase", start)

    def _parse_or(self, *, nesting: int) -> QueryExpression:
        expression = self._parse_and(nesting=nesting)
        operands = [expression]
        while self._accept(_TokenKind.OR):
            operands.append(self._parse_and(nesting=nesting))
        combined = combine_clauses(BooleanOperator.OR, *operands)
        assert combined is not None
        return combined

    def _parse_and(self, *, nesting: int) -> QueryExpression:
        operands: list[QueryExpression] = []
        # An explicit AND or a parenthesis ends a run even when both sides
        # happen to parse as plain text. Keep that boundary on round trips.
        join = False
        while True:
            plain = self._peek().kind is _TokenKind.WORD
            item = self._parse_unary(nesting=nesting)
            plain = plain and isinstance(item, TextExpression)
            if join and plain:
                previous = operands.pop()
                assert isinstance(previous, TextExpression) and isinstance(item, TextExpression)
                item = TextExpression(f"{previous.value} {item.value}")
            operands.append(item)
            explicit = self._accept(_TokenKind.AND)
            if not explicit and not self._starts_expression(self._peek().kind):
                break
            join = self.group_text and plain and not explicit
        combined = combine_clauses(BooleanOperator.AND, *operands)
        assert combined is not None
        return combined

    def _parse_unary(self, *, nesting: int) -> QueryExpression:
        if self._accept(_TokenKind.NOT):
            return NotExpression(self._parse_unary(nesting=nesting))
        return self._parse_primary(nesting=nesting)

    def _parse_primary(self, *, nesting: int) -> QueryExpression:
        token = self._peek()
        if self._accept(_TokenKind.LEFT_PAREN):
            if nesting >= self._max_nesting:
                _fail(f"query nesting exceeds {self._max_nesting}", token.position)
            expression = self._parse_or(nesting=nesting + 1)
            self._expect(_TokenKind.RIGHT_PAREN, "expected ')'")
            return expression
        if token.kind not in {_TokenKind.WORD, _TokenKind.PHRASE}:
            _fail("expected a search term", token.position)
        self._advance()
        if token.kind is _TokenKind.WORD:
            following = self._peek()
            if following.kind in _FIELD_OPERATORS:
                return self._parse_field(token)
            if following.kind is _TokenKind.WORD and following.value.casefold() == "is":
                set_token = self._tokens[self._index + 1]
                if set_token.kind is _TokenKind.NOT:
                    set_token = self._tokens[self._index + 2]
                if (set_token.kind is _TokenKind.WORD and set_token.value.casefold() == "set") or (
                    set_token.kind is _TokenKind.END and self._registry.resolve(token.value) is not None
                ):
                    return self._parse_presence(token)
        return TextExpression(token.value, phrase=token.kind is _TokenKind.PHRASE)

    def _resolve_field(self, name: _Token) -> FieldDefinition:
        field = self.registry.resolve(name.value)
        if field is None:
            if self._registry.resolve(name.value) is not None:
                _fail(f"{name.value!r} cannot be used in {self.scope} searches", name.position)
            _fail(
                f"unknown search field {name.value!r}",
                name.position,
                suggestions=self.registry.suggestions(name.value),
            )
        return field

    def _parse_presence(self, name: _Token) -> PresenceExpression:
        field = self._resolve_field(name)
        self._advance()
        is_set = not self._accept(_TokenKind.NOT)
        token = self._peek()
        if token.kind is not _TokenKind.WORD or token.value.casefold() != "set":
            _fail("expected 'SET' after 'IS' or 'IS NOT'", token.position)
        self._advance()
        return PresenceExpression(field, is_set=is_set)

    def _parse_field(self, name: _Token) -> QueryExpression:
        field = self._resolve_field(name)
        operator_token = self._advance()
        operator = {
            _TokenKind.COLON: ComparisonOperator.EQUAL,
            _TokenKind.LESS_THAN: ComparisonOperator.LESS_THAN,
            _TokenKind.LESS_THAN_OR_EQUAL: ComparisonOperator.LESS_THAN_OR_EQUAL,
            _TokenKind.GREATER_THAN: ComparisonOperator.GREATER_THAN,
            _TokenKind.GREATER_THAN_OR_EQUAL: ComparisonOperator.GREATER_THAN_OR_EQUAL,
        }[operator_token.kind]
        if self._accept(_TokenKind.LEFT_BRACKET):
            if operator is not ComparisonOperator.EQUAL:
                _fail("ranges must follow ':'", operator_token.position)
            return self._parse_range(field)
        value_token = self._expect_value()
        if (
            operator is ComparisonOperator.EQUAL
            and value_token.kind is _TokenKind.WORD
            and value_token.value.casefold() in {"any", "all"}
            and self._peek().position == value_token.position + len(value_token.value)
            and self._accept(_TokenKind.LEFT_PAREN)
        ):
            join = BooleanOperator.OR if value_token.value.casefold() == "any" else BooleanOperator.AND
            operands = []
            while True:
                item = self._expect_value()
                operands.append(
                    FieldExpression(field, operator, self._coerce(field, item), phrase=item.kind is _TokenKind.PHRASE)
                )
                if not self._accept(_TokenKind.COMMA):
                    break
            self._expect(_TokenKind.RIGHT_PAREN, "expected ',' or ')' after list value")
            return operands[0] if len(operands) == 1 else BooleanExpression(join, tuple(operands))
        if operator is not ComparisonOperator.EQUAL and not field.supports_range:
            _fail(f"{field.name} does not support comparisons", operator_token.position)
        return FieldExpression(
            field, operator, self._coerce(field, value_token), phrase=value_token.kind is _TokenKind.PHRASE
        )

    def _parse_range(self, field: FieldDefinition) -> FieldExpression:
        if not field.supports_range:
            _fail(f"{field.name} does not support ranges", self._peek().position)
        lower = self._expect_value()
        self._expect(_TokenKind.TO, "expected 'TO' in range")
        upper = self._expect_value()
        self._expect(_TokenKind.RIGHT_BRACKET, "expected ']' after range")
        return FieldExpression(
            field, ComparisonOperator.EQUAL, RangeValue(self._coerce(field, lower), self._coerce(field, upper))
        )

    def _coerce(self, field: FieldDefinition, token: _Token) -> ScalarValue:
        try:
            return self.registry.coerce(field, token.value, scope=self.scope)
        except ValueError as error:
            _fail(str(error), token.position, cause=error)

    def _expect_value(self) -> _Token:
        token = self._peek()
        if token.kind not in {_TokenKind.WORD, _TokenKind.PHRASE}:
            _fail("expected a field value", token.position)
        return self._advance()

    def _expect(self, kind: _TokenKind, message: str) -> _Token:
        token = self._peek()
        if token.kind is not kind:
            _fail(message, token.position)
        return self._advance()

    def _accept(self, kind: _TokenKind) -> bool:
        if self._peek().kind is not kind:
            return False
        self._advance()
        return True

    def _advance(self) -> _Token:
        token = self._tokens[self._index]
        self._index += 1
        return token

    def _peek(self) -> _Token:
        return self._tokens[self._index]

    @staticmethod
    def _starts_expression(kind: _TokenKind) -> bool:
        return kind in {_TokenKind.WORD, _TokenKind.PHRASE, _TokenKind.LEFT_PAREN, _TokenKind.NOT}


def _render_expression(expression: QueryExpression) -> str:
    """Render a parsed expression with its Boolean grouping preserved."""
    if isinstance(expression, TextExpression):
        return _quote(expression.value) if expression.phrase else expression.value
    if isinstance(expression, PresenceExpression):
        operator = "IS SET" if expression.is_set else "IS NOT SET"
        return f"{expression.field.name} {operator}"
    if isinstance(expression, FieldExpression):
        if isinstance(expression.value, RangeValue):
            value = f"[{_scalar(expression.value.lower)} TO {_scalar(expression.value.upper)}]"
        else:
            value = _quote(str(expression.value)) if expression.phrase else _scalar(expression.value)
        operator = {
            ComparisonOperator.EQUAL: ":",
            ComparisonOperator.LESS_THAN: "<",
            ComparisonOperator.LESS_THAN_OR_EQUAL: "<=",
            ComparisonOperator.GREATER_THAN: ">",
            ComparisonOperator.GREATER_THAN_OR_EQUAL: ">=",
        }[expression.operator]
        return f"{expression.field.name}{operator}{value}"
    if isinstance(expression, NotExpression):
        operand = _render_expression(expression.operand)
        if isinstance(expression.operand, BooleanExpression) or (
            isinstance(expression.operand, TextExpression) and not expression.operand.phrase and " " in operand
        ):
            operand = f"({operand})"
        return f"NOT {operand}"
    separator = f" {expression.operator.value.upper()} "
    return separator.join(_render_with_parentheses(operand, expression.operator) for operand in expression.operands)


def _render_with_parentheses(expression: QueryExpression, parent: BooleanOperator) -> str:
    rendered = _render_expression(expression)
    if isinstance(expression, BooleanExpression) and expression.operator is not parent:
        return f"({rendered})"
    return rendered


def render_value(value: str, *, quoted: bool) -> str:
    """Encode a field value as one token, preserving an explicit phrase."""
    if quoted or not value or value.upper() in _KEYWORDS or any(c.isspace() or c in _WORD_BREAKS for c in value):
        return _quote(value)
    return value


def tag_filter(kind: TagSemanticKind, authority: str, name: str) -> str:
    """Query text for builds carrying the named tag, in the most specific field that indexes it."""
    field = tag_name_fields(kind, authority, SearchScope.BUILDS)[-1]
    return f"{field}:{render_value(name, quoted=True)}"


def _quote(value: str) -> str:
    return f'"{value.replace("\\", "\\\\").replace('"', '\\"')}"'


def _scalar(value: ScalarValue) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


def _fail(
    message: str,
    position: int,
    *,
    suggestions: tuple[str, ...] = (),
    cause: Exception | None = None,
) -> NoReturn:
    raise QuerySyntaxError(message, position, suggestions=suggestions) from cause
