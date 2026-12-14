"""Find Python code worth reviewing. Findings never fail a check."""

import argparse
import ast
import re
import subprocess
import tomllib
from collections import Counter, defaultdict
from importlib.metadata import packages_distributions
from pathlib import Path
from textwrap import dedent
from typing import override

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from scripts.pytest_profile import print_profile

SOURCES = ("app.py", "squid/*.py", "packages/*/src/*.py", ":(exclude)squid/core/persistence/migrations/**")
IGNORE = r"# *(type|pyrefly|pyright|basedpyright): *ignore"
BRANCHES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.match_case)


def unimported_dependencies(imports: set[str]) -> list[str]:
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    # Imports can belong to a different distribution, e.g. bs4 comes from beautifulsoup4.
    installed = packages_distributions()
    used = {canonicalize_name(dist) for name in imports for dist in installed.get(name, [name])}
    if "ffmpeg" in imports:
        # typed-ffmpeg is a metapackage. Its versioned wheel provides ffmpeg.
        used.add(canonicalize_name("typed-ffmpeg"))
    return sorted(
        req.name
        for req in map(Requirement, project["dependencies"])
        if (not req.marker or req.marker.evaluate())
        and not req.name.startswith("squid-")
        and canonicalize_name(req.name) not in used
    )


def report_suppressions(base: str, counts: Counter[str]) -> None:
    result = subprocess.run(
        ["git", "grep", "-oE", IGNORE, base, "--", *SOURCES], capture_output=True, text=True, check=False
    )
    if result.returncode not in (0, 1):
        raise SystemExit(result.stderr)
    growth = counts.copy()
    # A line can suppress two different checkers.
    for row in result.stdout.splitlines():
        _, path, _ = row.split(":", 2)
        growth[path] -= 1
    print(f"\nType ignores · {counts.total()} ({growth.total():+} vs {base})")
    for path, increase in (+growth).most_common(5):
        print(f"  +{increase}  {path}")


class PythonReview(ast.NodeVisitor):
    def __init__(self) -> None:
        self.ignores: Counter[str] = Counter()
        self.imports: set[str] = set()
        self.mentions: Counter[str] = Counter()
        self.private: dict[str, str] = {}
        self.bodies: dict[str, list[str]] = defaultdict(list)
        self.hotspots: list[tuple[int, int, str]] = []
        self.branches = 0

    def scan(self, path: str, commits: int) -> None:
        source = Path(path).read_text(encoding="utf-8")
        self.ignores[path] = len(re.findall(IGNORE, source))
        self.mentions.update(re.findall(r"\b_[a-zA-Z]\w*", source))
        self.path = path
        self.commits = commits
        self.lines = source.splitlines()
        try:
            self.visit(ast.parse(source, filename=path))
        except SyntaxError as exc:
            print(f"Skipped {path}:{exc.lineno} · {exc.msg}")

    @override
    def visit_Import(self, node: ast.Import) -> None:
        self.imports.update(alias.name.split(".")[0] for alias in node.names)

    @override
    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if not node.level and node.module:
            self.imports.add(node.module.split(".")[0])

    @override
    def generic_visit(self, node: ast.AST) -> None:
        if isinstance(node, BRANCHES):
            self.branches += 1
        super().generic_visit(node)

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        location = f"{self.path}:{node.lineno}  {node.name}"
        if not node.decorator_list and node.name.startswith("_") and not node.name.startswith("__"):
            self.private[node.name] = location
        body = node.body[1:] if ast.get_docstring(node) is not None else node.body
        if body and node.end_lineno:
            start = body[0].lineno - 1
            if node.end_lineno - start >= 8:
                code = dedent("\n".join(self.lines[start : node.end_lineno]))
                self.bodies[code].append(location)

        # Count a nested function's branches only against that function.
        outer = self.branches
        self.branches = 0
        self.generic_visit(node)
        if self.commits > 1 and self.branches >= 10:
            self.hotspots.append((self.branches, self.commits, location))
        self.branches = outer

    visit_AsyncFunctionDef = visit_FunctionDef

    def report(self, base: str) -> None:
        print("Functions with many branches in frequently edited files · last 14 days")
        for branches, changes, location in sorted(self.hotspots, key=lambda row: row[0] * row[1], reverse=True)[:5]:
            print(f"  {branches:3} branches  {changes:3} file commits  {location}")

        print("\nIdentical function bodies · longest first")
        duplicates = [body for body, sites in self.bodies.items() if len(sites) > 1]
        for body in sorted(duplicates, key=lambda text: text.count("\n"), reverse=True)[:5]:
            print(f"  {len(body.splitlines()):3} lines  " + "\n             ".join(self.bodies[body]))

        candidates = [site for name, site in self.private.items() if self.mentions[name] == 1]
        print(f"\nPrivate functions mentioned only at their definition · {len(candidates)} candidates")
        for site in candidates[:5]:
            print(f"  {site}")
        print("\nExternal runtime dependencies without a direct import · check plugins and version pins")
        print("  " + (", ".join(unimported_dependencies(self.imports)) or "None"))
        report_suppressions(base, self.ignores)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?", default="HEAD", help="Compare type ignores against this revision")
    args = parser.parse_args()
    files = subprocess.check_output(["git", "ls-files", "-coz", "--exclude-standard", "--", *SOURCES], text=True)
    log = ["git", "log", "--no-merges", "--since=14.days", "--pretty=format:", "--name-only", "--no-renames"]
    commits = Counter(subprocess.check_output([*log, "--", *SOURCES], text=True).splitlines())
    review = PythonReview()
    for path in files.split("\0"):
        if Path(path).is_file():
            review.scan(path, commits[path])
    review.report(args.base)
    print()
    print_profile()


if __name__ == "__main__":
    main()
