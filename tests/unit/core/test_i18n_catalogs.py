"""Shipped catalogs are validated from source declarations, without build artifacts."""

import subprocess
from pathlib import Path

from squid_i18n.catalogs import collect


def test_generated_catalogs_match_declarations_and_translations_are_reviewed() -> None:
    result = subprocess.run(["squid-i18n", "check"], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert not result.stdout.strip(), result.stdout


def test_ui_frameworks_do_not_declare_translations() -> None:
    for package in ("squid-ui", "squid-ui-widgets", "squid-ui-discord"):
        assert not collect((Path("packages") / package / "src").rglob("*.py")), package
