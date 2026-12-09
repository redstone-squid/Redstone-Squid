"""Services act for the actor their application was opened with; only units of work hold the context."""

import ast
from functools import cached_property
from inspect import getmembers, isclass, isroutine
from pathlib import Path
from types import UnionType
from typing import get_args, get_origin, get_type_hints

from squid.bootstrap.submissions import SubmissionServices
from squid.core.actors import ActingContext
from squid.runtime import ApiApplication, BotApplication, WorkerApplication
from tests.support.source_tree import source_nodes, source_tree

CORE = Path(__file__).parents[2] / "squid" / "core"

# Core modules that may touch the ambient context: its definition, the worker invocation that
# binds it, and log capture, which attributes records to whatever invocation emitted them.
AMBIENT_CONTEXT_MODULES = {"actors.py", "worker_context.py", "diagnostics/log_capture.py"}


def _members(hint: object) -> tuple[object, ...]:
    return get_args(hint) if get_origin(hint) is UnionType else (hint,)


def _application_services() -> set[type]:
    services = set()
    for bundle in (ApiApplication, BotApplication, WorkerApplication, SubmissionServices):
        hints = list(get_type_hints(bundle).values())
        hints.extend(
            get_type_hints(prop.func)["return"] for prop in vars(bundle).values() if isinstance(prop, cached_property)
        )
        services.update(
            service
            for hint in hints
            for service in _members(hint)
            if isclass(service) and service.__module__.startswith("squid.")
        )
    # Each application holds the context it was opened for, to give its units of work.
    return services - {ActingContext}


def test_services_never_take_an_acting_context() -> None:
    failures = []
    for service in _application_services():
        operations = [("__init__", service.__init__)]
        operations.extend((name, member) for name, member in getmembers(service, isroutine) if not name.startswith("_"))
        for name, operation in operations:
            try:
                hints = get_type_hints(operation)
            except NameError, TypeError:
                continue
            if any(ActingContext in _members(hint) for hint in hints.values()):
                failures.append(f"{service.__name__}.{name}")
    assert not failures, sorted(failures)


def test_core_does_not_read_the_ambient_acting_context() -> None:
    readers = []
    for path in CORE.rglob("*.py"):
        if path.relative_to(CORE).as_posix() in AMBIENT_CONTEXT_MODULES:
            continue
        tree = source_tree(path)
        if any(isinstance(node, ast.Name) and node.id == "current_acting_context" for node in source_nodes(tree)):
            readers.append(path.relative_to(CORE).as_posix())
    assert not readers, sorted(readers)
