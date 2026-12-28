"""Bound spelling work by looking up alternatives once per distinct query word."""

from collections import defaultdict
from collections.abc import Iterable, Set
from itertools import batched
from math import prod

from sqlalchemy import (
    ARRAY,
    REAL,
    Select,
    Text,
    case,
    cast,
    column,
    false,
    func,
    literal,
    literal_column,
    select,
    table,
    union_all,
)
from sqlalchemy.dialects.postgresql import REGCLASS, TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import Subquery

from squid.core.search.application.query_analysis import analyze
from squid.core.search.domain.distance import spelling_quality
from squid.core.search.domain.text import TermExpansion, WordBoundary, close_distance, grams, is_cjk
from squid.core.search.models import SearchDocument, SearchTerm, SearchValue


async def expand_words(session: AsyncSession, words: Set[str], texts: frozenset[str] = frozenset()) -> TermExpansion:
    """Find prefix and typo candidates with a separate budget for each word.

    Levenshtein here is a cheap upper bound on the number of edits needed.
    Allow two edits per swap before scoring with Damerau-Levenshtein in Python.
    """
    alternatives: dict[str, frozenset[str]] = {}
    scores: dict[tuple[str, str], float] = {}
    for batch in batched(sorted(words), 16, strict=False):
        searches: list[Select[str, str]] = []
        for word in batch:
            term = SearchTerm.term
            prefix = term.like(word + "%")
            query = select(literal(word), term).where(
                term != word, func.length(term) <= 64, term.op("!~")("[[:digit:]]")
            )
            searches.append(query.where(prefix).order_by(func.length(term), term).limit(24))
            if len(word) == 3:
                continue
            budget = close_distance(word)
            # A middle swap in a four-letter word can destroy every gram.
            swaps = (
                [word[:i] + word[i : i + 2][::-1] + word[i + 2 :] for i in range(len(word) - 1)]
                if len(word) <= 16
                else []
            )
            near = (SearchTerm.grams.overlap(list(grams(word))) | term.in_(swaps)) & (
                func.abs(func.length(term) - len(word)) <= budget
            )
            # fuzzystrmatch rejects arguments longer than 255 characters.
            distance = case((func.length(term) <= 64, func.levenshtein_less_equal(term, word, 2 * budget)))
            searches.append(
                query.where(~prefix, near, distance <= 2 * budget)
                .order_by(case((term.in_(swaps), 0), else_=distance), func.length(term), term)
                .limit(96)
            )
        candidates: dict[str, list[tuple[float, str]]] = defaultdict(list)
        for word, term in await session.execute(union_all(searches[0], *searches[1:])):
            if quality := spelling_quality(word, term):
                candidates[word].append((quality, term))
        for word, matches in candidates.items():
            best = sorted(matches, key=lambda item: (-item[0], item[1]))[:24]
            alternatives[word] = frozenset(term for _, term in best)
            scores.update({(word, term): score for score, term in best})
    changes = [change for text in sorted(texts) for change in WordBoundary.candidates(text)]
    if not changes:
        return TermExpansion(alternatives, scores)
    # Verify vocabulary membership in one indexed lookup before adding phrase
    # alternatives to the SQL predicate for every potential break in a word.
    keys = {term for change in changes for term in change.replacement}
    known = set(await session.scalars(select(SearchTerm.term).where(SearchTerm.term.in_(keys))))
    return TermExpansion(alternatives, scores, tuple(c for c in changes if known.issuperset(c.replacement)))


async def common_word_counts(
    session: AsyncSession, words: Iterable[str], expansion: TermExpansion
) -> tuple[int, dict[str, int]]:
    """Estimate the number of indexed documents, and how many contain each common word or a close spelling.

    Counting a common word reads most of the index, but PostgreSQL's statistics already
    hold its frequency to within a few percent. Words they do not list are left out:
    those are rare enough to count through the index.
    """
    spellings: dict[str, frozenset[str]] = {}
    for word in words:
        changes = [change.replacement for change in expansion.boundaries if word in change.words]
        # Statistics cover single terms, not the phrases that a CJK run or a split word looks for.
        if not is_cjk(word) and all(len(replacement) == 1 for replacement in changes):
            spellings[word] = frozenset(expansion.matches(word)).union(*changes)
    stats = table("pg_stats", *map(column, ("schemaname", "tablename", "attname")), schema="pg_catalog")
    terms_column = cast(cast(literal_column("most_common_elems"), Text), ARRAY(Text))
    # Three summary numbers follow the frequencies, so unnesting both pads the terms with NULL.
    common = (
        select(
            func.unnest(terms_column).label("term"),
            func.unnest(literal_column("most_common_elem_freqs", ARRAY(REAL))).label("frequency"),
        )
        .select_from(stats)
        .where(
            stats.c.schemaname == func.current_schema(),
            stats.c.tablename == SearchDocument.__tablename__,
            stats.c.attname == SearchDocument.search_vector.key,
        )
        .subquery()
    )
    rows = await session.execute(
        select(common.c.term, common.c.frequency).where(common.c.term.in_(set().union(*spellings.values())))
    )
    frequencies: dict[str, float] = {term: frequency for term, frequency in rows}
    pages = table("pg_class", *map(column, ("oid", "reltuples")), schema="pg_catalog")
    rows_estimated: float | None = await session.scalar(
        select(pages.c.reltuples).where(pages.c.oid == cast(literal(SearchDocument.__tablename__), REGCLASS))
    )
    # A table that was never analyzed reports -1.
    total = max(int(rows_estimated or 0), 0)
    counts: dict[str, int] = {}
    for word, matches in spellings.items():
        if listed := [frequencies[match] for match in matches if match in frequencies]:
            counts[word] = round(total * (1 - prod(1 - frequency for frequency in listed)))
    return total, counts


async def title_matches(session: AsyncSession, text: str) -> Subquery:
    """Rank the best title or translation per resource for both autocomplete surfaces."""
    analysis = analyze(text)
    expansion = await expand_words(session, {word for word in analysis.clues if close_distance(word)})
    conditions = []
    words = analysis.clues
    for word in words:
        if is_cjk(word):
            run = analyze(word)
            keys = {pair for _, pair in run.pairs} or set(run.terms)
            source = " & ".join(f"'{key}'" for key in sorted(keys))
            conditions.append(func.strpos(SearchValue.unit_sequence, run.unit_sequence) > 0)
        else:
            source = " | ".join(f"'{key}'" for key in sorted(expansion.matches(word)))
            if word == words[-1] and word.isalpha():
                source += f" | '{word}':*"
        conditions.append(SearchValue.term_vector.bool_op("@@")(cast(source, TSQUERY)))
    if not conditions:
        conditions.append(false())
    normalized = " ".join(analysis.terms)
    title = SearchValue.normalized_text
    score = case(
        (title == normalized, 4),
        (title.startswith(normalized, autoescape=True), 3),
        (func.strpos(SearchValue.unit_sequence, analysis.unit_sequence) > 0, 2),
        else_=1,
    )
    return (
        select(SearchValue.document_id, func.max(score).label("score"))
        .where(SearchValue.field_name.in_(("title", "name", "subtitle")), *conditions)
        .group_by(SearchValue.document_id)
        .subquery()
    )
