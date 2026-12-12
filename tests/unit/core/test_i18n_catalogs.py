"""Shipped catalogs are validated from source declarations, without build artifacts."""

import subprocess
from pathlib import Path

from fluent.syntax import ast

from squid.core.i18n import locales_dir
from squid_i18n.catalogs import collect
from squid_i18n.compiler import parse_resource


def test_generated_catalogs_match_declarations_and_translations_are_reviewed() -> None:
    result = subprocess.run(["squid-i18n", "check"], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert not result.stdout.strip(), result.stdout


def test_ui_frameworks_do_not_declare_translations() -> None:
    for package in ("squid-ui", "squid-ui-widgets", "squid-ui-discord"):
        assert not collect((Path("packages") / package / "src").rglob("*.py")), package


def test_simplified_chinese_covers_every_application_message_and_attribute() -> None:
    def patterns(locale: str) -> set[tuple[str, str | None]]:
        found: set[tuple[str, str | None]] = set()
        for path in (locales_dir() / locale).glob("*.ftl"):
            for entry in parse_resource(path.read_text()).body:
                if isinstance(entry, ast.Message):
                    if entry.value is not None:
                        found.add((entry.id.name, None))
                    found.update((entry.id.name, attribute.id.name) for attribute in entry.attributes)
        return found

    assert not patterns("en") - patterns("zh-CN")
