"""Shipped catalogs are validated from source declarations, without build artifacts."""

from pathlib import Path

from squid_i18n.catalogs import collect
from squid_i18n.cli import run


def test_generated_catalogs_match_declarations_and_translations_are_reviewed() -> None:
    assert run("check", Path(".")) == []


def test_ui_frameworks_do_not_declare_translations() -> None:
    for package in ("squid-ui", "squid-ui-widgets", "squid-ui-discord"):
        assert not collect((Path("packages") / package / "src").rglob("*.py")), package
