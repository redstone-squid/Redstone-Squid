"""Declaration, binding, formatting, and rendering contracts."""

import pytest

from squid_i18n import (
    NUMBER,
    DeclarationError,
    Localization,
    Markup,
    localization_scope,
    resolve_text,
    source_text,
    tr,
)


def test_values_remain_data_and_attributes_share_bindings() -> None:
    name = "}\ninjected = @everyone *x*"
    message = tr(t"greeting = Hello {name}\n    .label = Label {name}", markdown=True)
    assert source_text(message) == "Hello }\ninjected = @everyone *x*"
    assert source_text(message.attribute("label")).startswith("Label }")
    with pytest.raises(DeclarationError, match="Unknown attribute"):
        message.attribute("missing")
    with pytest.raises(TypeError):
        str(message)


def test_translation_is_deferred_and_source_text_ignores_reader_locale() -> None:
    name = "Alex"
    message = tr(t"hello = Hello {name}\n    .label = Label")
    locale = Localization("zh-CN", ("hello = 你好 { $name }\n",))
    with localization_scope(locale):
        assert message.resolve() == "你好 Alex"
        assert source_text(message) == "Hello Alex"
        assert message.attribute("label").resolve() == "Label"
    assert source_text(message, format="plain") == "Hello Alex"


def test_bad_translation_is_reported_once_without_logging_values(caplog: pytest.LogCaptureFixture) -> None:
    name = "private-name"
    message = tr(t"broken-greeting = Hello {name}")
    locale = Localization("zh-CN", ("broken-greeting = { NUMBER($name) }\n",))
    assert resolve_text(message, locale).content == "Hello private-name"
    assert resolve_text(message, locale).content == "Hello private-name"
    assert [record.getMessage() for record in caplog.records] == [
        "Fluent translation of broken-greeting in zh-CN failed; falling back to English"
    ]


def test_fallback_retains_reader_locale_for_nested_messages() -> None:
    child = tr(t"child = Hello")
    parent = tr(t"parent = Notice: {child}")
    with localization_scope(Localization("fr", ("child = Bonjour",))):
        assert parent.resolve() == "Notice: Bonjour"


def test_plain_and_markdown_declarations_have_explicit_interpolation_rules() -> None:
    name = "*Ada* @everyone"
    literal = tr(t"plain-greeting = Hello {name}")
    formatted = tr(t"markdown-greeting = **Hello** {name}", markdown=True)

    assert resolve_text(literal, Localization()).markup is Markup.PLAIN
    assert source_text(literal) == "Hello *Ada* @everyone"
    assert resolve_text(formatted, Localization()).markup is Markup.MARKDOWN
    assert source_text(formatted) == "**Hello** \\*Ada\\* @everyone"


def test_markdown_selectors_compare_original_bindings_before_escaping_output() -> None:
    state = "needs-review"
    message = tr(
        t"""markdown-status = {{ {state} ->
        [needs-review] {state}
       *[other] wrong
    }}""",
        markdown=True,
    )

    assert source_text(message) == "needs-review"


def test_invalid_conversions_are_rejected_at_capture() -> None:
    value = 12345
    with pytest.raises(DeclarationError, match="Only !s"):
        tr(t"{value!a}", key="ascii")
    with pytest.raises(DeclarationError, match="Conflicting conversions"):
        tr(t"{value} / {value!s}", key="mixed")
    with pytest.raises(DeclarationError, match="original value"):
        tr(t"{NUMBER(value)!s}", key="number")
    with pytest.raises(DeclarationError, match="Conflicting conversions"):
        tr(t"{value!s} / {value!r}", key="mixed-conversions")
    nested = tr("Nested", key="nested")
    with pytest.raises(TypeError):
        tr(t"{nested!s}", key="eager")
