"""Normalizing a render result into the document the planners are handed."""

import pytest

import squid_ui as sl
from squid_ui.authoring.semantic import Document
from squid_ui.content.assets import Asset, InlineAsset
from squid_ui.errors import LayoutInvariantError


def test_a_document_passes_through_with_its_assets():
    document = Document((sl.paragraph("body"),), assets=(), key="k")
    assert Document.of(document) is document


def test_one_node_becomes_a_single_child():
    assert Document.of(sl.paragraph("body")).children == (sl.paragraph("body"),)


def test_a_sequence_becomes_the_children_in_order():
    nodes = [sl.paragraph("first"), sl.paragraph("second")]
    assert Document.of(nodes).children == tuple(nodes)


def test_returned_text_is_refused_rather_than_taken_apart():
    """`str` is a `Sequence`, so the sequence branch would plan one node per character."""
    with pytest.raises(LayoutInvariantError, match="returned text"):
        Document.of("body")  # type: ignore[arg-type]


def test_returned_bytes_are_refused_for_the_same_reason():
    with pytest.raises(LayoutInvariantError, match="returned text"):
        Document.of(b"body")  # type: ignore[arg-type]


def test_an_empty_sequence_is_an_empty_document():
    assert Document.of([]).children == ()
    assert Document.of([]).assets == ()


def test_assets_survive_a_document_passed_through():
    asset = Asset(key="k", name="x.png", media_type="image/png", source=InlineAsset(b"x"))
    document = Document((sl.paragraph("body"),), assets=(asset,))
    assert Document.of(document).assets == (asset,)
