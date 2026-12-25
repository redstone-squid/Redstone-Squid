"""Choose local checks from the diff and untracked files. CI still checks cross-package behavior."""

import argparse
import os
import shlex
import subprocess
from collections.abc import Iterator
from pathlib import Path


def test_targets(paths: set[str]) -> list[str]:
    targets: set[Path] = set()
    for path in paths:
        if not path.endswith((".py", ".ftl", "pyproject.toml")):
            continue
        match Path(path).parts:
            case "packages", package, *_:
                target = Path("packages", package, "tests")
            case "tests", ("unit" | "architecture" | "e2e" | "fuzz"), *_:
                target = Path(path)
                if not target.is_file() or not target.name.startswith("test_"):
                    target = target.parent
            case "squid", "core", context, *_:
                target = Path("tests/unit", context)
            case "squid", "bot", feature, *_:
                target = Path("tests/unit/bot", feature)
                if not target.is_dir():
                    target = target.parent
            case "squid", module, *_:
                target = Path("tests/unit", module)
                if module.endswith(".py"):
                    target = target.with_name(f"test_{module}")
            case _:
                continue
        if target.is_file() or (target.is_dir() and any(target.rglob("test_*.py"))):
            targets.add(target)
    return sorted(str(p) for p in targets if targets.isdisjoint(p.parents))


def checks(paths: set[str], base: str) -> Iterator[list[str]]:
    yield ["git", "diff", "--check", base, "--"]
    if any(
        p.endswith((".py", ".ftl", "pyproject.toml", "uv.lock")) or "/locales/" in p
        for p in paths
        if not p.startswith("web/")
    ):
        yield ["just", "lint", "typecheck", "i18n-check"]
    contracts = {"contracts/openapi.json", "contracts/vocabulary.json"}
    if paths & contracts or any(
        p.startswith(("squid/api/", "squid/core/", "squid/locales/", "scripts/export_contracts.py")) for p in paths
    ):
        yield ["uv", "run", "--locked", "python", "-m", "scripts.export_contracts", "--check"]
    if targets := test_targets(paths):
        yield ["just", "test", *targets]
    if "contracts/openapi.json" in paths or any(
        p.startswith(("web/src/generated/", "web/openapi-ts.config.ts", "web/scripts/check-sdk.ts")) for p in paths
    ):
        yield ["bun", "run", "--cwd", "web", "sdk:check"]
    if paths & contracts or any(p.startswith("web/") and not p.endswith(".md") for p in paths):
        yield ["bun", "run", "--cwd", "web", "check"]
        yield ["bun", "run", "--cwd", "web", "vitest", "run", "--changed", base, "--passWithNoTests"]
    if any(p.startswith("cli/") for p in paths):
        yield ["cargo", "test", "--manifest-path", "cli/Cargo.toml", "--locked", "--workspace"]
    if any(p.startswith("native/schematic-video/") for p in paths):
        manifest = ["--manifest-path", "native/schematic-video/Cargo.toml"]
        cargo = ["cargo", "+1.100.0"]
        yield [*cargo, "fmt", *manifest, "--check"]
        yield [*cargo, "test", "--locked", *manifest]
        yield [*cargo, "build", "--locked", *manifest]
    if any(p.startswith("minecraft/") for p in paths):
        yield ["minecraft/gradlew.bat" if os.name == "nt" else "minecraft/gradlew", "-p", "minecraft", "build"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?", default="HEAD")
    parser.add_argument("--list", action="store_true", help="Print the selected commands without running them")
    args = parser.parse_args()
    revision = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", "--end-of-options", args.base + "^{commit}"],
        text=True,
        capture_output=True,
        check=False,
    )
    if revision.returncode:
        parser.error(f"Unknown base revision {args.base!r}")
    base = revision.stdout.strip()
    tracked = subprocess.check_output(["git", "diff", "-z", "--name-only", "--no-renames", base, "--"])
    new = subprocess.check_output(["git", "ls-files", "-z", "--others", "--exclude-standard"])
    paths = set(os.fsdecode(tracked + new).split("\0")) - {""}
    if not paths:
        print(f"No changes since {args.base}. Pass a base revision, e.g. just check HEAD~1.")
        return
    if any(p.startswith(("tests/integration/", "tests/deployment/")) for p in paths):
        print("Docker tests are separate. Run just test on the changed test paths.")
    for command in checks(paths, base):
        print(shlex.join(command), flush=True)
        if not args.list:
            result = subprocess.run(command, check=False)
            if result.returncode:
                raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
