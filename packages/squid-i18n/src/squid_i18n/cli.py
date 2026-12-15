"""Generate English Fluent resources and check translations."""

import argparse
import re
import tomllib
from pathlib import Path

from babel import Locale, UnknownLocaleError

from squid_i18n.catalogs import collect, english_catalog, validate
from squid_i18n.errors import CatalogError


def distributions(root: Path) -> list[tuple[Path, Path]]:
    """Locate application and workspace resources using their distribution boundaries."""
    sources = {root / "squid"}
    for manifest in (*root.glob("pyproject.toml"), *(root / "packages").glob("*/pyproject.toml")):
        metadata = tomllib.loads(manifest.read_text(encoding="utf-8"))
        name = metadata.get("project", {}).get("name")
        if not name or name == "squid-i18n":
            continue
        build = metadata.get("tool", {}).get("uv", {}).get("build-backend", {})
        modules = build.get("module-name", name.replace("-", "_"))
        for module in [modules] if isinstance(modules, str) else modules:
            path = module.replace(".", "/")
            source = manifest.parent / build.get("module-root", "src") / path
            if "module-root" not in build and not source.is_dir():
                source = manifest.parent / path
            sources.add(source)
    return [(source, source / "locales") for source in sorted(sources) if source.is_dir()]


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
    for source_root, locales in distributions(root):
        found = collect(source_root.rglob("*.py"))
        if not found and not locales.exists():
            continue
        english = locales / "en"
        supplemental = tuple(path.read_text() for path in sorted(english.glob("*.ftl")) if path.name != "messages.ftl")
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
            english.mkdir(parents=True, exist_ok=True)
            catalog.write_text(source)
        if target_locale is not None:
            catalog = locales / target_locale / "messages.ftl"
            if not catalog.exists():
                catalog.parent.mkdir(parents=True, exist_ok=True)
                catalog.touch()
        for directory in sorted(locales.iterdir()):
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
    except (CatalogError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
