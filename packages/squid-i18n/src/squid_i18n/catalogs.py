"""Extract English Fluent messages from Python and validate translations against their bindings."""

import ast as python
import re
import tokenize
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import override

from fluent.syntax import ast
from fluent.syntax.visitor import Visitor

from squid_i18n.compiler import Declaration, compile_template, parse_resource
from squid_i18n.errors import CatalogError, DeclarationError
from squid_i18n.expressions import DEVELOPER_OPTIONS, OPTION_NAMES, Option, checked_options
from squid_i18n.runtime import compile_catalog


@dataclass(frozen=True)
class LocatedDeclaration:
    declaration: Declaration
    location: str
    markdown: bool = False


_MODULES = {"squid_i18n", "squid_i18n.text", "squid_ui", "squid_ui.text", "squid_ui.content.text"}
_CONSTRUCTORS = {"tr", "md_tr"}


class _Calls(python.NodeVisitor):
    """Recognize direct declarations, imported aliases and qualified Squid calls."""

    def __init__(self) -> None:
        # Keep bare names available through application re-exports.
        self.names = {name: name for name in _CONSTRUCTORS}
        self.calls: list[tuple[python.Call, bool]] = []

    @override
    def visit_Module(self, node: python.Module) -> None:
        # A function can use a module imported below its definition.
        for statement in node.body:
            if isinstance(statement, python.Import | python.ImportFrom):
                self.visit_Import(statement)
        self.generic_visit(node)

    @override
    def visit_Import(self, node: python.Import | python.ImportFrom) -> None:
        for alias in node.names:
            if isinstance(node, python.Import):
                # "import package.module" binds package unless an alias is given.
                name = alias.asname or alias.name.partition(".")[0]
                module = alias.name if alias.asname else name
            else:
                name = alias.asname or alias.name
                if alias.name in _CONSTRUCTORS and (node.module in _MODULES or node.level or name == alias.name):
                    self.names[name] = alias.name
                    continue
                module = f"{node.module}.{alias.name}"
            if module.partition(".")[0] in _MODULES:
                self.names[name] = module
            else:
                self.names.pop(name, None)

    visit_ImportFrom = visit_Import

    def _reference(self, value: python.expr) -> str | None:
        """Resolve a name or attribute chain without evaluating the expression."""
        if isinstance(value, python.Name):
            return self.names.get(value.id)
        if isinstance(value, python.Attribute) and (owner := self._reference(value.value)):
            if owner in _MODULES and value.attr in _CONSTRUCTORS:
                return value.attr
            return f"{owner}.{value.attr}"
        return None

    @override
    def visit_Call(self, node: python.Call) -> None:
        name = self._reference(node.func)
        if name in _CONSTRUCTORS:
            self.calls.append((node, name == "md_tr"))
        self.generic_visit(node)

    @override
    def visit_Assign(self, node: python.Assign | python.AnnAssign | python.NamedExpr) -> None:
        self.generic_visit(node)
        if node.value is None:
            return
        reference = self._reference(node.value)
        for target in node.targets if isinstance(node, python.Assign) else (node.target,):
            if isinstance(target, python.Name):
                if reference is None:
                    self.names.pop(target.id, None)
                else:
                    self.names[target.id] = reference

    visit_AnnAssign = visit_NamedExpr = visit_Assign

    @override
    def visit_FunctionDef(
        self, node: python.FunctionDef | python.AsyncFunctionDef | python.ClassDef | python.Lambda
    ) -> None:
        # Defaults, annotations, bases and decorators use the enclosing scope.
        for child in python.iter_child_nodes(node):
            if not isinstance(child, python.stmt) and child is not node.body:
                self.visit(child)
        if not isinstance(node, python.Lambda):
            self.names.pop(node.name, None)
        outer = self.names
        self.names = outer.copy()
        if not isinstance(node, python.ClassDef):
            for parameter in python.iter_child_nodes(node.args):
                if isinstance(parameter, python.arg):
                    self.names.pop(parameter.arg, None)
        if isinstance(node, python.Lambda):
            self.visit(node.body)
        else:
            for statement in node.body:
                self.visit(statement)
        self.names = outer

    visit_AsyncFunctionDef = visit_ClassDef = visit_Lambda = visit_FunctionDef


def extract(source: str, filename: str = "<source>") -> list[LocatedDeclaration]:
    """Collect literal tr and md_tr calls without executing the source."""
    # Even aliases name the original function in the import. Python normalizes
    # identifiers before exposing them in the AST.
    if not re.search(r"\b(?:md_)?tr\b", unicodedata.normalize("NFKC", source)):
        return []
    visitor = _Calls()
    visitor.visit(python.parse(source, filename))
    found: list[LocatedDeclaration] = []
    for node, markdown in visitor.calls:
        location = f"{filename}:{node.lineno}"
        if len(node.args) != 1 or len(node.keywords) > 1 or (node.keywords and node.keywords[0].arg != "key"):
            msg = f"{location}: use one literal declaration with optional key="
            raise DeclarationError(msg)
        key = None
        if node.keywords:
            value = node.keywords[0].value
            if not isinstance(value, python.Constant) or not isinstance(value.value, str):
                msg = f"{location}: key= must be a literal string"
                raise DeclarationError(msg)
            key = value.value
        argument = node.args[0]
        if isinstance(argument, python.Constant) and isinstance(argument.value, str):
            parts = [argument]
        elif isinstance(argument, python.TemplateStr):
            parts = argument.values
        else:
            msg = f"{location}: use a literal string or t-string declaration"
            raise DeclarationError(msg)
        strings = [""]
        expressions: list[str] = []
        conversions: list[str | None] = []
        for part in parts:
            if isinstance(part, python.Constant):
                strings[-1] += str(part.value)
            elif isinstance(part, python.Interpolation):
                if part.format_spec is not None and (
                    not isinstance(part.format_spec, python.JoinedStr) or part.format_spec.values
                ):
                    msg = f"{location}: use NUMBER or DATETIME for formatting"
                    raise DeclarationError(msg)
                expressions.append(part.str or python.unparse(part.value))
                conversions.append(None if part.conversion == -1 else chr(part.conversion))
                strings.append("")
        try:
            declaration = compile_template(tuple(strings), tuple(expressions), key, conversions=tuple(conversions))
        except (CatalogError, DeclarationError) as error:
            msg = f"{location}: {error}"
            raise DeclarationError(msg) from error
        found.append(LocatedDeclaration(declaration, location, markdown))
    return found


def collect(paths: Iterable[Path]) -> list[LocatedDeclaration]:
    found: list[LocatedDeclaration] = []
    for path in sorted(paths):
        with tokenize.open(path) as source:
            found.extend(extract(source.read(), str(path)))
    return found


def english_catalog(found: Iterable[LocatedDeclaration], supplemental: tuple[str, ...] = ()) -> str:
    """Validate declarations and return the English Fluent resource in ID order."""
    entries: dict[str, LocatedDeclaration] = {}
    for item in found:
        declaration = item.declaration
        key = declaration.identifier
        previous = entries.setdefault(key, item)
        if previous.markdown != item.markdown:
            reason = "mixed tr and md_tr formatting"
        elif previous.declaration.source != declaration.source:
            reason = "different English messages"
        elif previous.declaration.bindings != declaration.bindings:
            reason = "different Python bindings"
        else:
            continue
        msg = f"Conflicting declaration for {key} at {previous.location} and {item.location} ({reason})"
        raise CatalogError(msg)
    source = "\n".join(entries[key].declaration.source for key in sorted(entries))
    source = "\n".join(line if line.strip(" \t\r") else "" for line in source.split("\n"))
    validate("en", (source, *supplemental), (item.declaration for item in entries.values()))
    return source


class _Dependencies(Visitor):
    def __init__(self, key: str) -> None:
        self.key = key
        self.conditional = False
        self.variables: set[tuple[str, str | None, bool]] = set()
        self.references: set[tuple[str, bool]] = set()
        self.terms: list[tuple[str, dict[str, str]]] = []

    def visit_SelectExpression(self, node: ast.SelectExpression) -> None:
        # A term may omit a selector to choose the default variant. Bindings
        # inside other variants need not be present on that invocation.
        previous = self.conditional
        self.conditional = True
        self.generic_visit(node)
        self.conditional = previous

    def visit_VariableReference(self, node: ast.VariableReference) -> None:
        self.variables.add((node.id.name, None, self.conditional))

    def visit_MessageReference(self, node: ast.MessageReference) -> None:
        key = node.id.name + ("." + node.attribute.name if node.attribute else "")
        self.references.add((key, self.conditional))

    def visit_TermReference(self, node: ast.TermReference) -> None:
        # Terms have their own argument scope with literal named arguments.
        key = "-" + node.id.name + ("." + node.attribute.name if node.attribute else "")
        arguments = node.arguments.named if node.arguments is not None else ()
        known = {arg.name.name: "NUMBER" if isinstance(arg.value, ast.NumberLiteral) else "text" for arg in arguments}
        self.terms.append((key, known))

    def visit_FunctionReference(self, node: ast.FunctionReference) -> None:
        function = node.id.name
        if function not in OPTION_NAMES:
            msg = f"{self.key}: unsupported function {function}"
            raise CatalogError(msg)
        if len(node.arguments.positional) != 1:
            msg = f"{self.key}: {function} requires one value"
            raise CatalogError(msg)
        operand: ast.InlineExpression | ast.Placeable | ast.SelectExpression = node.arguments.positional[0]
        while isinstance(operand, ast.Placeable):
            operand = operand.expression
        if isinstance(operand, ast.VariableReference):
            self.variables.add((operand.id.name, function, self.conditional))
        elif isinstance(operand, ast.FunctionReference) and operand.id.name == function:
            self.visit(operand)
        elif function != "NUMBER" or not isinstance(operand, ast.NumberLiteral):
            msg = f"{self.key}: incompatible argument to {function}"
            raise CatalogError(msg)

        options: dict[str, Option] = {}
        for argument in node.arguments.named:
            name = argument.name.name
            if name in DEVELOPER_OPTIONS or name not in OPTION_NAMES[function].values():
                msg = f"{self.key}: {function} option {name} cannot be set in Fluent"
                raise CatalogError(msg)
            if isinstance(argument.value, ast.NumberLiteral):
                # Fluent encodes booleans as 0 or 1.
                try:
                    value = int(argument.value.value)
                except ValueError as error:
                    msg = f"{self.key}: expected an integer for {name}"
                    raise CatalogError(msg) from error
                options[name] = bool(value) if name == "useGrouping" and value in (0, 1) else value
            else:
                options[name] = argument.value.parse()["value"]
        try:
            checked_options(function, options, fluent=True)
        except DeclarationError as error:
            msg = f"{self.key}: {error}"
            raise CatalogError(msg) from error


def _starts_subtext(pattern: ast.Pattern, *, at_line_start: bool = True) -> bool:
    """Whether a line of the pattern's text, or of a variant's, starts with Discord's -# marker."""
    for element in pattern.elements:
        if isinstance(element, ast.TextElement):
            lines = element.value.split("\n")
            if any(line.lstrip(" \t").startswith("-#") for line in lines[0 if at_line_start else 1 :]):
                return True
            at_line_start = element.value.endswith("\n")
            continue
        if isinstance(element.expression, ast.SelectExpression) and any(
            _starts_subtext(variant.value, at_line_start=at_line_start) for variant in element.expression.variants
        ):
            return True
        at_line_start = False
    return False


def validate(locale: str, resources: tuple[str, ...], declarations: Iterable[Declaration]) -> None:
    """Reject syntax, reference, cycle, function and external-variable errors."""
    compile_catalog(locale, resources)
    dependencies: dict[str, _Dependencies] = {}
    for resource in resources:
        for entry in parse_resource(resource).body:
            if not isinstance(entry, ast.Message | ast.Term):
                continue
            key = ("-" if isinstance(entry, ast.Term) else "") + entry.id.name
            patterns = [(key, entry.value)] + [(key + "." + attr.id.name, attr.value) for attr in entry.attributes]
            for name, pattern in patterns:
                if pattern is None:
                    continue
                if _starts_subtext(pattern):
                    msg = f"{name}: Discord subtext (-#) prints literally. Put small print in a note"
                    raise CatalogError(msg)
                dependency = _Dependencies(name)
                dependency.visit(pattern)
                dependencies[name] = dependency

    # Compilation already rejects reference cycles. Shared messages and
    # attributes only need their transitive variables computed once per catalog.
    @cache
    def variables(key: str) -> set[tuple[str, str | None, bool]]:
        if key not in dependencies:
            return set()
        dependency = dependencies[key]
        names = dependency.variables.copy()
        for reference, conditional in dependency.references:
            names.update((name, func, optional or conditional) for name, func, optional in variables(reference))
        return names

    def check_bindings(key: str, known: dict[str, str], allowed: set[str] | None = None) -> None:
        uses = variables(key)
        if allowed is None:
            missing = {name for name, _, conditional in uses if not conditional} - known.keys()
        else:
            missing = {name for name, _, _ in uses} - allowed
        if missing:
            msg = f"{key}: uncaptured arguments: {', '.join(sorted(missing))}"
            raise CatalogError(msg)
        for name, function, _ in uses:
            if function is not None and name in known and function != known[name]:
                msg = f"{key}: {function} cannot format ${name} bound as {known[name]}"
                raise CatalogError(msg)

    for dependency in dependencies.values():
        for key, known in dependency.terms:
            check_bindings(key, known)

    for declaration in declarations:
        keys = [declaration.identifier] + [declaration.identifier + "." + attr for attr in declaration.attributes]
        allowed = {slot.name for slot in declaration.slots}
        # Unformatted captures have no static type. Explicit conversions and
        # formatter constructors constrain their uses, including in helper messages.
        known = {name: "text" for name, conversion, _ in declaration.bindings if conversion is not None}
        known.update((slot.name, slot.function) for slot in declaration.slots if slot.function is not None)
        for key in keys:
            check_bindings(key, known, allowed)
