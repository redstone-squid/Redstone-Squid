"""Static authoring and translation checks share the runtime grammar."""

from pathlib import Path

import pytest

from squid_i18n import CatalogError
from squid_i18n.catalogs import english_catalog, extract, validate
from squid_i18n.cli import run


def test_extraction_never_evaluates_python() -> None:
    found = extract('raise RuntimeError("do not import")\ntr(t"hello = Hello {(name := compute())}")', "sample.py")
    source = english_catalog(found)
    assert "hello = Hello { $name }" in source
    assert found[0].declaration.slots[0].name == "name"


def test_conflicting_duplicate_is_rejected() -> None:
    with pytest.raises(CatalogError, match="Conflicting"):
        english_catalog(extract('tr(t"hello = Hello")\ntr(t"hello = Goodbye")'))


@pytest.mark.parametrize(
    "translation",
    [
        "hello = { $missing }",
        "hello = { helper }\nhelper = { $missing }",
        "hello = { absent }",
        "hello = { hello }",
        "hello = { INVALID($name) }",
        'hello = { NUMBER($name, style: "percent") }',
        "hello = first\nhello = second",
        "hello = -# { $name }",
        "hello =\n    { $name ->\n       *[other] Hi\n        -# small\n    }",
    ],
)
def test_invalid_translation_is_rejected(translation: str) -> None:
    declarations = [item.declaration for item in extract('tr(t"hello = Hello {name}")')]
    with pytest.raises(CatalogError):
        validate("de", (translation,), declarations)


def test_catalog_updates_only_write_changed_english_messages(tmp_path: Path) -> None:
    source = tmp_path / "squid" / "messages.py"
    source.parent.mkdir()
    source.write_text('tr(t"hello = Hello")')
    run("init", tmp_path, "fr")
    translation = tmp_path / "squid/locales/fr/messages.ftl"
    translated = "# Keep this translator comment.\nhello = Bonjour\n"
    translation.write_text(translated)

    source.write_text('\ntr(t"hello = Hello")')
    run("check", tmp_path)
    source.write_text('tr(t"hello = Hello")\ntr(t"bye = Bye")')
    with pytest.raises(CatalogError, match="generated catalog is stale"):
        run("check", tmp_path)
    run("check", tmp_path, fix=True)
    run("check", tmp_path)
    assert translation.read_text() == translated


def test_markdown_declarations_and_imported_aliases_extract_without_execution() -> None:
    found = extract(
        "from squid_i18n import (\n    md_tr as translated,\n)\n"
        'translated(t"ready = **Ready**")\n'
        'translated(t"hello = Hello {name}")'
    )

    assert [item.declaration.identifier for item in found] == ["ready", "hello"]


@pytest.mark.parametrize("module", ["standalone", "family.ext.adapter"])
def test_workspace_catalogs_belong_to_the_configured_module(tmp_path: Path, module: str) -> None:
    package = tmp_path / "packages" / "example-adapter"
    source = package / "src" / module.replace(".", "/")
    source.mkdir(parents=True)
    (package / "pyproject.toml").write_text(
        f'[project]\nname = "example-adapter"\n[tool.uv.build-backend]\nmodule-name = "{module}"\n'
    )
    (source / "messages.py").write_text('tr(t"hello = Hello")')

    run("extract", tmp_path)

    assert "hello = Hello" in (source / "locales/en/messages.ftl").read_text()
    assert sorted(package.rglob("messages.ftl")) == [source / "locales/en/messages.ftl"]
    run("check", tmp_path)
