"""Generate English Fluent resources and check translations."""

import argparse
import re
import tomllib
from pathlib import Path

from babel import Locale, UnknownLocaleError

from squid_i18n.catalogs import collect, english_catalog, validate
from squid_i18n.errors import CatalogError


def distributions(root: Path) -> dict[Path, Path]:
    """Locate application and workspace resources using their distribution boundaries."""
    if not root.is_dir():
        msg = f"{root}: expected an existing project directory"
        raise CatalogError(msg)
    sources: set[Path] = set()
    if not (root / "pyproject.toml").exists():
        sources.add(root / "squid")
    for manifest in (*root.glob("pyproject.toml"), *(root / "packages").glob("*/pyproject.toml")):
        try:
            metadata = tomllib.loads(manifest.read_text(encoding="utf-8"))
            name = metadata.get("project", {}).get("name")
            uv = metadata.get("tool", {}).get("uv", {})
            build = uv.get("build-backend", {})
        except (tomllib.TOMLDecodeError, AttributeError) as error:
            msg = f"{manifest}: invalid project configuration ({error})"
            raise CatalogError(msg) from error
        if name is None:
            continue
        if not isinstance(name, str) or not name:
            msg = f"{manifest}: expected a project name"
            raise CatalogError(msg)
        if not isinstance(build, dict) or not isinstance(build.get("module-root", "src"), str):
            msg = f"{manifest}: expected a build-backend table with an optional module-root string"
            raise CatalogError(msg)
        default = re.sub(r"[-_.]+", "_", name).lower()
        modules = build.get("module-name", default)
        if isinstance(modules, str):
            modules = [modules]
        if not isinstance(modules, list) or not modules:
            msg = f"{manifest}: module-name must be a string or list of module names"
            raise CatalogError(msg)
        for module in modules:
            if not isinstance(module, str) or not all(part.isidentifier() for part in module.split(".")):
                msg = f"{manifest}: invalid module-name {module!r}"
                raise CatalogError(msg)
            path = Path(*module.split("."))
            source = manifest.parent / build.get("module-root", "src") / path
            if "module-root" not in build and not source.is_dir():
                source = manifest.parent / path
            # The bot is a non-package workspace root with a flat squid/ tree.
            if manifest.parent == root and not build and not source.is_dir() and uv.get("package") is False:
                source = root / "squid"
            sources.add(source)
    owners = {source: source / "locales" for source in sorted(sources) if source.is_dir()}
    if not owners:
        msg = f"{root}: no packages found. Check project.name or tool.uv.build-backend module-name and module-root"
        raise CatalogError(msg)
    return owners


def run(command: str, root: Path, locale: str | None = None, *, fix: bool = False) -> None:
    target_locale = None
    if command == "init":
        if not locale or locale.lower() == "en" or not re.fullmatch(r"[a-zA-Z0-9_-]+", locale):
            msg = "Choose a translation locale other than en"
            raise CatalogError(msg)
        try:
            Locale.parse(locale.replace("-", "_"))
        except (UnknownLocaleError, ValueError) as error:
            msg = f"Unsupported Fluent locale: {locale}"
            raise CatalogError(msg) from error
        target_locale = locale
    writes: dict[Path, str] = {}
    has_messages = False
    owners = distributions(root)
    for source_root, locales in owners.items():
        paths: list[Path] = []
        for directory, children, files in source_root.walk():
            # A nested module with its own catalog owns its entire subtree.
            children[:] = [child for child in children if directory / child not in owners]
            paths.extend(directory / name for name in files if name.endswith(".py"))
        found = collect(paths)
        if not found and not locales.exists():
            continue
        english = locales / "en"
        supplemental = tuple(path.read_text() for path in sorted(english.glob("*.ftl")) if path.name != "messages.ftl")
        if found or supplemental:
            has_messages = True
        try:
            source = english_catalog(found, supplemental)
        except CatalogError as error:
            msg = f"{english}: {error}"
            raise CatalogError(msg) from error
        catalog = english / "messages.ftl"
        if not catalog.exists() or catalog.read_text() != source:
            if command == "check" and not fix:
                msg = f"{english}: generated catalog is stale. Run squid-i18n check --fix"
                raise CatalogError(msg)
            writes[catalog] = source
        if target_locale is not None:
            catalog = locales / target_locale / "messages.ftl"
            if not catalog.exists():
                writes[catalog] = ""
        for directory in sorted(locales.glob("*")):
            if not directory.is_dir() or directory.name == "en":
                continue
            files = sorted(directory.glob("*.ftl"))
            if not files:
                continue
            resources = tuple(path.read_text() for path in files)
            try:
                validate(directory.name, resources, (item.declaration for item in found))
            except CatalogError as error:
                msg = f"{directory}: {error}"
                raise CatalogError(msg) from error

    if target_locale and not has_messages:
        msg = f"{root}: no messages to translate. Declare messages with tr or md_tr"
        raise CatalogError(msg)
    # A bad translation in one package must not modify the other packages.
    for catalog, contents in writes.items():
        catalog.parent.mkdir(parents=True, exist_ok=True)
        catalog.write_text(contents)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("extract", "check", "init"))
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--locale")
    parser.add_argument("--fix", action="store_true", help="Regenerate stale English catalogs during check")
    args = parser.parse_args()
    if args.fix and args.command != "check":
        parser.error("--fix requires check")
    try:
        run(args.command, args.root, args.locale, fix=args.fix)
    except (OSError, SyntaxError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
