"""Presentation choices preserve references independently of shape and preference."""

from dataclasses import replace

import pytest

import squid_ui as ui
from squid_ui.authoring.presentations import (
    alternative,
    alternatives,
    change_interaction,
    equivalent,
    losses,
    omit,
    ref,
)
from squid_ui.errors import LayoutInvariantError
from squid_ui.paths import Position
from squid_ui.planning.semantic_correspondence import check_alternative


def test_reordered_choices_share_meaning_without_a_baseline() -> None:
    width = ui.paragraph("Width: 3", key="width")
    edition = ui.paragraph("Edition: Java", key="edition")
    content = ui.stack(width, edition, key="source")
    full = alternative(content, key="full", fidelity=equivalent(), preference=10)
    compact = alternative(ui.stack(edition, width, key="compact"), key="compact", fidelity=equivalent())
    group = alternatives(compact, full, content=content, key="summary")
    for choice in group.choices:
        checked = check_alternative(group, choice)
        assert frozenset(unit for covered in checked.coverage.values() for unit in covered) == checked.source.leaves
        assert checked.omitted == frozenset()
    assert check_alternative(group, compact) == check_alternative(replace(group, choices=(full, compact)), compact)


def test_known_omission_cannot_claim_equivalence() -> None:
    width = ui.paragraph("3", key="width")
    content = ui.stack(width, ui.paragraph("Java", key="edition"))
    compact = alternative(width, key="compact", fidelity=equivalent())
    group = alternatives(compact, content=content, key="summary")
    with pytest.raises(LayoutInvariantError, match="omissions"):
        check_alternative(group, compact)
    declared = replace(compact, fidelity=losses(omit("edition")))
    checked = check_alternative(group, declared)
    assert checked.omitted == frozenset({ref(Position("stack", 0), "edition")})
    with pytest.raises(LayoutInvariantError, match="omissions"):
        check_alternative(group, replace(compact, fidelity=losses(omit("width"))))


def test_callback_changes_require_specific_declarations_without_invocation() -> None:
    async def original(event: ui.PressEvent[object]) -> None:
        raise AssertionError("planning must not invoke handlers")

    async def replacement(event: ui.PressEvent[object]) -> None:
        raise AssertionError("planning must not invoke handlers")

    button = ui.action("Open", original, key="open")
    content = ui.actions(button, key="actions", overflow="menu")
    changed = ui.actions(replace(button, destination=ui.semantic.Press(replacement)), key="actions", overflow="menu")
    choice = alternative(changed, key="changed", fidelity=equivalent())
    group = alternatives(choice, content=content, key="toolbar")
    with pytest.raises(LayoutInvariantError, match="undeclared interaction"):
        check_alternative(group, choice)
    permitted = replace(choice, fidelity=losses(change_interaction("open", attribute="on_trigger")))
    assert check_alternative(group, permitted).coverage
    with pytest.raises(LayoutInvariantError, match="unknown interaction attribute"):
        check_alternative(group, replace(choice, fidelity=losses(change_interaction("open", attribute="typo"))))


def test_changed_link_destination_is_behavior() -> None:
    content = ui.actions(ui.link("Docs", "https://example.com/old", key="docs"), key="links", overflow="menu")
    changed = ui.actions(ui.link("Docs", "https://example.com/new", key="docs"), key="links", overflow="menu")
    choice = alternative(changed, key="new", fidelity=equivalent())
    with pytest.raises(LayoutInvariantError, match="undeclared interaction"):
        check_alternative(alternatives(choice, content=content, key="toolbar"), choice)
