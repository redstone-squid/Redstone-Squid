"""Analyze search values and queries while preserving offsets into the original text.

The index needs individual CJK graphemes for substring lookup. Ranking treats a
contiguous run as one clue so a long string has the same influence as one word.
"""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import pairwise

import regex

# Script extensions include characters shared between scripts, such as the
# Japanese prolonged sound mark. Restrict them to letters to exclude punctuation.
_CJK = r"[[\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}]&&[\p{L}\p{Nl}]]"
_CJK_RUN = regex.compile(rf"(?:{_CJK}\p{{M}}*)+", regex.V1)
_LATIN = regex.compile(r"\p{Script=Latin}")
# Match measurements and versions before splitting on punctuation. A pure
# ASCII value can bypass the Unicode property lookups for the remaining words.
DOOR_SIZE = re.compile(
    r"(?<!\w)(\d{1,9})\s*[x*\N{MULTIPLICATION SIGN}]\s*(\d{1,9})(?:\s*[x*\N{MULTIPLICATION SIGN}]\s*(\d{1,9}))?(?!\w)",
    re.IGNORECASE,
)
_NUMBER = (
    r"[0-9]+(?:\s*(?:[x*]|by)\s*[0-9]+){1,2}(?![a-z0-9])"
    r"|[0-9]+(?:\.[0-9]+)? *(?:- *)?(?:[gr]t|ticks?)(?![a-z0-9])"
    r"|[0-9]+(?:\.[0-9]+){1,2}[a-z]*"
)
_ASCII_TERM = re.compile(rf"{_NUMBER}|[a-z0-9]+")
_TERM = regex.compile(
    rf"{_NUMBER}|{_CJK}\p{{M}}*|[[\p{{L}}\p{{N}}]--{_CJK}][[\p{{L}}\p{{N}}\p{{M}}]--{_CJK}]*", regex.V1
)
_DIMENSION_SEPARATOR = re.compile(r"(?<=[0-9])\s*(?:[x*]|by)\s*(?=[0-9])")


@dataclass(frozen=True, slots=True)
class Token:
    """A normalized term and its half-open range in the original value."""

    term: str
    start: int
    end: int

    def prefix_span(self, value: str, prefix: str) -> tuple[int, int]:
        """Include whole input graphemes even when a prefix ends inside a ligature."""
        source = value[self.start : self.end]
        if source.isascii():
            return self.start, self.start + len(prefix)
        _, offsets = _fold(source)
        return self.start, self.start + offsets[len(prefix) - 1][1]


@lru_cache(maxsize=4096)
def _fold_cluster(cluster: str) -> str:
    """Keep voicing marks and Hangul syllables intact when folding Latin accents."""
    folded = unicodedata.normalize("NFKC", cluster).casefold().replace("\N{MULTIPLICATION SIGN}", "x")
    if _LATIN.match(folded):
        return "".join(char for char in unicodedata.normalize("NFD", folded) if not unicodedata.combining(char))
    return folded


def _fold(value: str) -> tuple[str, list[tuple[int, int]]]:
    parts: list[str] = []
    offsets: list[tuple[int, int]] = []
    start = 0
    for grapheme in unicodedata.iter_graphemes(value):
        source = str(grapheme)
        end = start + len(source)
        folded = _fold_cluster(source)
        parts.append(folded)
        offsets.extend([(start, end)] * len(folded))
        start = end
    return "".join(parts), offsets


def _key(term: str) -> str:
    if term[0].isdigit():
        if term[-1].isdigit():
            return _DIMENSION_SEPARATOR.sub("x", term)
        return term.replace(" ", "").replace("-", "")
    return term


def tokenize(value: str) -> tuple[Token, ...]:
    """Split text into normalized terms with their offsets in `value`."""
    if value.isascii():
        return tuple(
            Token(_key(match.group()), match.start(), match.end()) for match in _ASCII_TERM.finditer(value.lower())
        )
    normalized, offsets = _fold(value)
    return tuple(
        Token(_key(match.group()), offsets[match.start()][0], offsets[match.end() - 1][1])
        for match in _TERM.finditer(normalized)
    )


def terms(value: str) -> tuple[str, ...]:
    """Return positional terms in order, without allocating source ranges."""
    if value.isascii():
        return tuple(_key(term) for term in _ASCII_TERM.findall(value.lower()))
    normalized = "".join(_fold_cluster(str(cluster)) for cluster in unicodedata.iter_graphemes(value))
    return tuple(_key(term) for term in _TERM.findall(normalized))


def is_cjk(term: str) -> bool:
    """Recognize a normalized CJK grapheme or a contiguous mixed-script run."""
    return not term.isascii() and _CJK_RUN.fullmatch(term) is not None


@dataclass(frozen=True, slots=True)
class TextAnalysis:
    """Index keys and source offsets for a single value. Pairs use zero-based term positions."""

    tokens: tuple[Token, ...]
    terms: tuple[str, ...]
    pairs: tuple[tuple[int, str], ...]
    clue_tokens: tuple[Token, ...]
    unit_sequence: str

    @property
    def clues(self) -> tuple[str, ...]:
        return tuple(token.term for token in self.clue_tokens)

    @classmethod
    def from_value(cls, value: str) -> TextAnalysis:
        tokens = tokenize(value)
        keys = tuple(t.term for t in tokens)
        if value.isascii():
            return cls(tokens, keys, (), tokens, f" {' '.join(keys)} ")

        runs: list[Token] = []
        pairs: list[tuple[int, str]] = []
        units: list[str] = []
        start = 0
        while start < len(tokens):
            token = tokens[start]
            if not is_cjk(token.term):
                runs.append(token)
                units.append(token.term)
                start += 1
                continue
            if start and is_cjk(keys[start - 1]):
                # Punctuation or whitespace separated these two runs. Keep a
                # double space so an SQL substring cannot straddle the break.
                units.append("")
            end = start + 1
            while end < len(tokens) and tokens[end].start <= tokens[end - 1].end and is_cjk(keys[end]):
                pairs.append((end - 1, keys[end - 1] + keys[end]))
                end += 1
            runs.append(Token("".join(keys[start:end]), token.start, tokens[end - 1].end))
            units.extend(keys[start:end])
            start = end
        return cls(tokens, keys, tuple(pairs), tuple(runs), f" {' '.join(units)} ")


def clue_tokens(value: str) -> tuple[Token, ...]:
    """Coalesce adjacent CJK graphemes, respecting breaks in the original value."""
    return tokenize(value) if value.isascii() else TextAnalysis.from_value(value).clue_tokens


def clues(value: str) -> tuple[str, ...]:
    """Return the normalized words, protected tokens and CJK runs of a query."""
    return terms(value) if value.isascii() else TextAnalysis.from_value(value).clues


def unit_sequence(value: str) -> str:
    """Pad term boundaries and mark separated CJK runs with two spaces."""
    return TextAnalysis.from_value(value).unit_sequence


def normalize_text(value: str) -> str:
    """Fold text for whole-value comparisons, such as `restriction:"No Entities"`."""
    return " ".join(terms(value))


def grams(term: str) -> tuple[str, ...]:
    """Distinct overlapping pairs and triples for vocabulary candidate lookup."""
    if is_cjk(term):
        return ()
    return tuple(dict.fromkeys(term[i : i + n] for n in (2, 3) for i in range(len(term) - n + 1)))


def close_distance(term: str) -> int:
    """Return the spelling budget. Three-letter queries only allow prefixes."""
    if len(term) < 3 or len(term) > 64 or any(character.isdigit() for character in term) or is_cjk(term):
        return 0
    return 1 if len(term) <= 6 else 2 if len(term) <= 10 else 3


@dataclass(frozen=True, slots=True)
class WordBoundary:
    """An alternative spelling of one or two consecutive query words."""

    text: str
    original: str
    words: tuple[str, ...]
    replacement: tuple[str, ...]

    @classmethod
    def candidates(cls, text: str) -> tuple[WordBoundary, ...]:
        """Consider one missing or extra separator between substantial words."""
        tokens = clue_tokens(text)
        if len(tokens) > 16:
            return ()
        candidates: list[WordBoundary] = []
        for token in tokens:
            word = token.term
            if word.isalpha() and not is_cjk(word) and 7 <= len(word) <= 24:
                candidates.extend(
                    cls(text, text[token.start : token.end], (word,), (word[:i], word[i:]))
                    for i in range(3, len(word) - 2)
                )
        for first, second in pairwise(tokens):
            words = (first.term, second.term)
            if all(word.isalpha() and not is_cjk(word) and 3 <= len(word) <= 16 for word in words):
                candidates.append(cls(text, text[first.start : second.end], words, ("".join(words),)))
        return tuple(candidates)


@dataclass(frozen=True, slots=True)
class TermExpansion:
    """Accepted alternatives shared by filtering, ranking and explanations."""

    close: Mapping[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])
    scores: Mapping[tuple[str, str], float] = field(default_factory=dict[tuple[str, str], float])
    boundaries: tuple[WordBoundary, ...] = ()

    def matches(self, term: str) -> frozenset[str]:
        """Return the term and its close spellings."""
        return self.close.get(term, frozenset()) | {term}

    def quality(self, word: str, match: str) -> float:
        if word == match:
            return 1.0
        return self.scores.get((word, match), 0.0)

    def method(self, word: str, match: str) -> str:
        if word == match:
            return "exact"
        return "prefix" if match.startswith(word) else "fuzzy"
