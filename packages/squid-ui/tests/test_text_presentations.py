"""Combined presentations retain source ranges and explicit loss declarations."""

from dataclasses import replace
from typing import Literal

import pytest

import squid_ui as ui
from squid_i18n import tree
from squid_ui.authoring.presentations import alternative, alternatives, equivalent, losses, present_text, ref, shorten
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import LayoutInvariantError
from squid_ui.paths import Position
from squid_ui.planning.semantic_correspondence import check_alternative
from squid_ui.planning.text_presentations import ResolvedText, resolve_presentation_text


def test_combined_text_checks_each_shortening_separately() -> None:
    content = ui.stack(ui.paragraph("Six blocks wide", key="size"), ui.paragraph("Java", key="edition"))
    operation = shorten("size", max_chars=3)
    compact = present_text(operation, " / ", ref("edition"), key="summary")
    choice = alternative(compact, key="compact", fidelity=losses(operation))
    checked = check_alternative(alternatives(choice, content=content, key="build"), choice)
    result = resolve_presentation_text(checked, ref("summary"), localization=NEUTRAL)
    assert isinstance(result, ResolvedText)
    assert "".join(tree.plain(node) for node in result.nodes) == "Six / Java"
    assert result.fragments[0].source == ref(Position("stack", 0), "size")
    assert (result.fragments[0].source_start, result.fragments[0].source_end) == (0, 3)
    assert result.fragments[0].removed_chars == 12
    assert result.fragments[2].removed_chars == 0
    assert checked.asserted == frozenset()


def test_arbitrary_prose_cannot_masquerade_as_checked_shortening() -> None:
    content = ui.paragraph("A long description", key="description")
    operation = shorten("description", max_chars=6)
    choice = alternative(ui.paragraph("A long", key="description"), key="compact", fidelity=losses(operation))
    group = alternatives(choice, content=content, key="summary")
    with pytest.raises(LayoutInvariantError, match="source-referenced text fragments"):
        check_alternative(group, choice)
    asserted = replace(choice, fidelity=equivalent())
    assert check_alternative(group, asserted).asserted == frozenset({ref("description")})


def test_fragment_cannot_exceed_declared_loss() -> None:
    content = ui.paragraph("Description", key="description")
    operation = shorten("description", max_chars=8)
    choice = alternative(present_text(operation, key="text"), key="compact", fidelity=equivalent())
    group = alternatives(choice, content=content, key="summary")
    with pytest.raises(LayoutInvariantError, match="undeclared shortening"):
        check_alternative(group, choice)
    with pytest.raises(LayoutInvariantError, match="undeclared shortening"):
        check_alternative(group, replace(choice, fidelity=losses(shorten("description", max_chars=3))))


def test_shortening_uses_localized_text_and_preserves_styles() -> None:
    content = ui.paragraph(ui.strong(ui.tr(t"fragment-description = Original text")), key="description")
    operation = shorten("description", max_chars=4, keep="tail")
    choice = alternative(present_text(operation, key="text"), key="compact", fidelity=losses(operation))
    checked = check_alternative(alternatives(choice, content=content, key="summary"), choice)
    locale = Localization(locale="fr", resources=("fragment-description = Texte traduit",))
    result = resolve_presentation_text(checked, ref("text"), localization=locale)
    assert isinstance(result, ResolvedText)
    assert "".join(tree.plain(node) for node in result.nodes) == "duit"
    assert result.nodes[0].kind == "strong"
    assert result.fragments[0].source_length == len("Texte traduit")
    assert result.fragments[0].source_start == len("Texte traduit") - 4


def test_zero_length_shortening_has_an_empty_source_range() -> None:
    content = ui.paragraph("abc", key="description")
    operation = shorten("description", max_chars=0, keep="tail")
    choice = alternative(present_text(operation, key="text"), key="empty", fidelity=losses(operation))
    checked = check_alternative(alternatives(choice, content=content, key="summary"), choice)
    result = resolve_presentation_text(checked, ref("text"), localization=NEUTRAL)
    assert isinstance(result, ResolvedText)
    assert result.nodes == ()
    assert (result.fragments[0].source_start, result.fragments[0].source_end) == (3, 3)
    assert result.fragments[0].removed_chars == 3


def test_full_and_shortened_fragments_keep_link_destinations() -> None:
    content = ui.paragraph(ui.text_link("Documentation", "https://example.com"), key="docs")
    full = alternative(present_text(ref("docs"), key="text"), key="full", fidelity=equivalent())
    operation = shorten("docs", max_chars=3)
    compact = alternative(present_text(operation, key="text"), key="compact", fidelity=losses(operation))
    group = alternatives(full, compact, content=content, key="help")
    checked = check_alternative(group, full)
    result = resolve_presentation_text(checked, ref("text"), localization=NEUTRAL)
    assert isinstance(result, ResolvedText)
    assert result.nodes[0].kind == "link"
    assert dict(result.nodes[0].attrs)["href"] == "https://example.com"
    shortened = resolve_presentation_text(check_alternative(group, compact), ref("text"), localization=NEUTRAL)
    assert isinstance(shortened, ResolvedText)
    assert tree.plain(shortened.nodes[0]) == "Doc"
    assert shortened.nodes[0].kind == "link"
    assert dict(shortened.nodes[0].attrs)["href"] == "https://example.com"


def test_field_fragments_must_preserve_labels_as_well_as_values() -> None:
    content = ui.fields(ui.field("Width", "3 blocks", key="width"))
    value_only = alternative(present_text(ref("width", "value"), key="text"), key="bare", fidelity=equivalent())
    group = alternatives(value_only, content=content, key="build")
    with pytest.raises(LayoutInvariantError, match="omissions"):
        check_alternative(group, value_only)
    labeled = replace(value_only, node=present_text(ref("width", "label"), ": ", ref("width", "value"), key="text"))
    checked = check_alternative(group, labeled)
    result = resolve_presentation_text(checked, ref("text"), localization=NEUTRAL)
    assert isinstance(result, ResolvedText)
    assert "".join(tree.plain(node) for node in result.nodes) == "Width: 3 blocks"


@pytest.mark.parametrize("keep", ["head", "tail"])
def test_checked_shortening_does_not_claim_a_partial_entity_range(keep: Literal["head", "tail"]) -> None:
    operation = shorten("mention", max_chars=3, keep=keep)
    choice = alternative(present_text(operation, key="text"), key="short", fidelity=losses(operation))
    checked = check_alternative(
        alternatives(choice, content=ui.paragraph(ui.mention(123456789), key="mention"), key="choice"), choice
    )
    result = resolve_presentation_text(checked, ref("text"), localization=NEUTRAL)
    assert isinstance(result, ResolvedText)
    assert result.nodes == ()
    fragment = result.fragments[0]
    assert fragment.source_start == fragment.source_end
    assert fragment.removed_chars == fragment.source_length
