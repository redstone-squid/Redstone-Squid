"""String selectors compile to the same scoped operations as typed selectors."""

import pytest

import squid_ui as ui
from squid_ui.authoring import semantic as s
from squid_ui.selectors import SelectorSyntaxError, index_tree, parse, query, select


async def pressed(event: ui.PressEvent) -> None: ...


def tree() -> object:
    return ui.stack(
        ui.section(
            ui.heading("Editor"),
            s.ActionControls(
                (
                    s.Action("save", "Save", pressed),
                    s.Action("cancel", "Cancel", pressed, available=False),
                ),
                key="toolbar",
            ),
        ),
        ui.paragraph("Ready"),
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('Action[key="save"]', ["save"]),
        ("Action[available=false]", ["cancel"]),
        ('Action[label*="av"]', ["save"]),
        ('Section Action:not([key="cancel"])', ["save"]),
        ("ActionControls > Action", ["save", "cancel"]),
        ('Action:is([key="cancel"], [key="save"])', ["save", "cancel"]),
        ('Action[key="cancel"], Action[key="save"]', ["save", "cancel"]),
        ("Action, Action", ["save", "cancel"]),
        ('ActionControls:has(> Action[key="save"])', ["toolbar"]),
        ("ActionControls:has(:scope > Action)", ["toolbar"]),
        ('Section [key="save"]', ["save"]),
        ("Section :is(Action)", ["save", "cancel"]),
        ("Action[guard=null]", ["save", "cancel"]),
        ("Action[available]", ["save", "cancel"]),
    ],
)
def test_css_subset(source: str, expected: list[str]) -> None:
    found = query(index_tree(tree()), parse(source)).all()
    assert [match.key for match in found] == expected


def test_scoped_has_cannot_match_an_outer_ancestor() -> None:
    assert not query(index_tree(tree()), parse("Section:has(Stack Action)")).exists()
    assert query(index_tree(tree()), parse('Paragraph[text="Ready"]')).count() == 1
    assert query(index_tree(tree()), parse("Heading[level=2]")).count() == 1
    assert query(index_tree(tree()), parse("Heading[level=2e0]")).count() == 1
    assert query(index_tree(tree()), parse("Thing", types={"Thing": s.Action})).count() == 2


def test_parser_and_builder_have_identical_results() -> None:
    captured = index_tree(tree())
    typed = select(s.Section).descendants(select(s.Action).key("save"))
    assert query(captured, typed).all() == query(captured, parse('Section Action[key="save"]')).all()


@pytest.mark.parametrize(
    "source",
    [
        "",
        "Unknown",
        "#save",
        ".button",
        "Action[",
        "Action[key=save]",
        'Action[key="save]',
        "Action,",
        "Action >",
        "Action:visible",
        "Action:has()",
        "Action)",
        "Action[label=2]",
        "__import__(os)",
        'Action[key="\\q"]',
        "Action[key=null]",
    ],
)
def test_invalid_syntax_has_source_position(source: str) -> None:
    with pytest.raises(SelectorSyntaxError, match="offset") as error:
        parse(source)
    assert "^" in str(error.value)


def test_nested_pseudo_classes_and_relative_has_lists() -> None:
    captured = index_tree(tree())
    result = query(captured, parse('ActionControls:not(:has([key="missing"])):has(> Heading, > Action)'))
    assert result.one().key == "toolbar"
    with pytest.raises(SelectorSyntaxError, match="nesting"):
        parse(":is(" * 65 + "*" + ")" * 65)


def test_presence_uses_query_metadata_and_own_text() -> None:
    captured = index_tree(tree())
    assert query(captured, parse("[qualified_key]")).count() == 3
    assert query(captured, parse("[text]")).count() == 2
    assert query(captured, parse("Heading[level=2e0]")).count() == 1


def test_query_accepts_strings_and_preserves_scope() -> None:
    captured = index_tree(tree())
    section = query(captured, "Section").one()
    source = 'Action[key="save"]'
    assert query(captured, source, within=section).all() == query(captured, parse(source), within=section).all()
    assert query(captured, ":scope", within=section, include_scope=True).one() == section
    assert not query(captured, "Stack Action", within=section).exists()
    assert query(captured, "Control", types={"Control": s.Action}).count() == 2
    with pytest.raises(SelectorSyntaxError, match="unknown type"):
        query(captured, "Control")
    with pytest.raises(SelectorSyntaxError, match="offset"):
        query(captured, "Action[")
