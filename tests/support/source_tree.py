"""Cached source parsing for architecture tests."""

import ast
from functools import cache
from pathlib import Path


def source_tree(path: Path) -> ast.Module:
    """Cache one AST per resolved path while architecture rules run.

    Later file edits are not detected. Callers share the returned tree and must not mutate it.
    """
    return _source_tree(path.resolve())


@cache
def _source_tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


@cache
def source_nodes(tree: ast.Module) -> tuple[ast.AST, ...]:
    """Share one traversal of a parsed module across read-only architecture checks."""
    return tuple(ast.walk(tree))


def clear_source_cache() -> None:
    """Release cached syntax trees before other suites run in this worker."""
    source_nodes.cache_clear()
    _source_tree.cache_clear()
