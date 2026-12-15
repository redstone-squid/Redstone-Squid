"""Bound spelling work by looking up alternatives once per distinct query word."""

from collections import defaultdict
from collections.abc import Set
from itertools import batched

from sqlalchemy import Select, case, cast, false, func, literal, select, union_all
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import Subquery

from squid.core.search.application.query_analysis import analyze
from squid.core.search.domain.distance import spelling_quality
from squid.core.search.domain.text import TermExpansion, WordBoundary, close_distance, grams, is_cjk
from squid.core.search.models import SearchTerm, SearchValue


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
