"""Subprocess import checks that install their blocker before loading the package."""

import importlib
import importlib.abc
import importlib.machinery
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import override


def _isolated_import(imports: Sequence[str], *blocked: str) -> None:
    """Import each of `imports` with `blocked` unimportable, and prove none of them arrived.

    The child-process half of `assert_imports_without`. Both halves are needed: refusing the
    import proves nothing reached for the module directly, and the `sys.modules` check catches
    a name that arrived transitively before the finder was installed.
    """

    class BlockImports(importlib.abc.MetaPathFinder):
        @override
        def find_spec(
            self, fullname: str, path: Sequence[str] | None = None, target: object = None
        ) -> importlib.machinery.ModuleSpec | None:
            if any(fullname == name or fullname.startswith(f"{name}.") for name in blocked):
                raise ModuleNotFoundError(fullname)
            return None

    sys.meta_path.insert(0, BlockImports())
    for name in imports:
        importlib.import_module(name)
    leaked = {
        module for module in sys.modules if any(module == name or module.startswith(f"{name}.") for name in blocked)
    }
    assert not leaked, f"{list(imports)} pulled in {sorted(leaked)}"


def assert_imports_without(imports: str | Sequence[str], *blocked: str) -> None:
    """Import modules in a fresh interpreter with the named packages blocked."""
    names = (imports,) if isinstance(imports, str) else tuple(imports)
    subprocess.run([sys.executable, str(Path(__file__)), str(len(names)), *names, *blocked], check=True)


if __name__ == "__main__":
    if not sys.flags.safe_path:
        # Resolve application modules from the caller's directory as python -c does.
        sys.path[0] = str(Path.cwd())
    end = 2 + int(sys.argv[1])
    _isolated_import(sys.argv[2:end], *sys.argv[end:])
