"""Tests for the tokenizer shared by indexing, querying and highlighting."""

from squid.core.search.domain.distance import spelling_quality
from squid.core.search.domain.text import TextAnalysis, Token, clues, normalize_text, terms, tokenize


def test_tokens_fold_case_accents_and_the_multiplication_sign() -> None:
    assert terms("Pístón 2\N{MULTIPLICATION SIGN}2 Glass-Door") == ("piston", "2x2", "glass", "door")


def test_symbols_and_emoji_never_become_terms() -> None:
    assert terms("🤖 No Observers ?x6 Door* · Locational") == ("no", "observers", "x6", "door", "locational")


def test_offsets_point_into_the_original_text() -> None:
    text = "🤖 Café Door"
    tokens = tokenize(text)

    assert tokens == (Token("cafe", 2, 6), Token("door", 7, 11))
    assert [text[token.start : token.end] for token in tokens] == ["Café", "Door"]


def test_whole_values_compare_after_normalization() -> None:
    assert normalize_text("  No   Entities ") == normalize_text("no entities") == "no entities"


def test_mixed_queries_use_one_clue_per_contiguous_run() -> None:
    dimension = "\uff13\N{MULTIPLICATION SIGN}\uff13"
    value = f"🤖 {dimension}无缝・活塞门 by Steve42"
    analysis = TextAnalysis.from_value(value)

    assert analysis.terms == terms(value) == ("3x3", "无", "缝", "活", "塞", "门", "by", "steve42")
    assert analysis.unit_sequence == " 3x3 无 缝  活 塞 门 by steve42 "
    assert analysis.pairs == ((1, "无缝"), (3, "活塞"), (4, "塞门"))
    assert [value[token.start : token.end] for token in analysis.clue_tokens] == [
        dimension,
        "无缝",
        "活塞门",
        "by",
        "Steve42",
    ]
    assert clues("3 by 3 ピストン門 1.21.1 3.5s") == ("3x3", "ピストン門", "1.21.1", "3.5s")
    assert clues("0-tick 3 gt 15 rt") == ("0tick", "3gt", "15rt")


def test_normalization_preserves_voicing_syllables_and_original_prefixes() -> None:
    assert terms("ひびぴ ﾋﾟ ヒ\u309a 문") == ("ひ", "び", "ぴ", "ピ", "ピ", "문")
    name = "🤖 Cafe\u0301Door"
    (token,) = tokenize(name)
    assert token.prefix_span(name, "cafe") == (2, 7)


def test_spelling_scores_reward_plausible_typos_within_the_edit_budget() -> None:
    assert spelling_quality("piston", "piston") == 1
    assert spelling_quality("pisston", "piston") > spelling_quality("pitson", "piston")
    assert (
        spelling_quality("pitson", "piston")
        > spelling_quality("puston", "piston")
        > spelling_quality("pxston", "piston")
    )
    assert spelling_quality("seam", "seamless") > 0
    assert spelling_quality("form", "from") > 0
    assert spelling_quality("pistonnn", "piston") > 0
    assert (
        spelling_quality("piist", "piston") == spelling_quality("3x3", "3x4") == spelling_quality("活塞门", "活塞") == 0
    )
