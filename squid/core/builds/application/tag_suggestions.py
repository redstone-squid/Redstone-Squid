"""Help staff read a tag name found on one build: the tags it may mean and its words in the post."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from rapidfuzz.distance import Levenshtein

from squid.core.builds.domain.tags import UnresolvedTagKind
from squid.core.tags.domain import TagAuthority, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition

TAG_KINDS: dict[UnresolvedTagKind, TagSemanticKind] = {
    "restriction": TagSemanticKind.RESTRICTION,
    "pattern": TagSemanticKind.PATTERN,
    "showcase": TagSemanticKind.SHOWCASE,
}
_MIN_SCORE = 0.7
_CONTAINED_SCORE = 0.75
_CONTEXT = 80
_NEGATION = re.compile(r"\b(?:no|not|non|without|zero|never)\b|less\b|\b(?:non|un)", re.IGNORECASE)


def _letters(text: str) -> str:
    return re.sub(r"[\W_]", "", text.casefold())


class TagSuggestions:
    """Match names against the approved tags of their kind.

    Names here match no tag or alias once case and spacing are ignored, so this also ignores
    punctuation and accepts small typos and a name containing the tag's. "Contained" and
    "uncontained" are close but opposite, so a name and tag must agree on whether they negate.
    """

    def __init__(self, tags: Iterable[TagDefinition]) -> None:
        self._terms: dict[TagSemanticKind, list[tuple[TagDefinition, bool, list[str]]]] = {}
        for tag in tags:
            if tag.value_type != TagValueType.NONE or (
                tag.semantic_kind is not TagSemanticKind.SHOWCASE and tag.authority is not TagAuthority.OFFICIAL
            ):
                continue
            terms = [letters for term in (tag.display_name, *tag.alias_names) if (letters := _letters(term))]
            negated = _NEGATION.search(tag.display_name) is not None
            self._terms.setdefault(tag.semantic_kind, []).append((tag, negated, terms))

    def best(self, kind: UnresolvedTagKind, name: str, *, limit: int = 2) -> tuple[str, ...]:
        """Keys of the tags `name` may mean, closest first."""
        target = _letters(name)
        if not target:
            return ()
        negated = _NEGATION.search(name) is not None
        scored = [
            (max(self._score(target, term) for term in terms), tag.stable_key)
            for tag, tag_negated, terms in self._terms.get(TAG_KINDS[kind], ())
            if tag_negated == negated and terms
        ]
        scored = sorted((item for item in scored if item[0] >= _MIN_SCORE), key=lambda item: -item[0])
        return tuple(key for _, key in scored[:limit])

    @staticmethod
    def _score(target: str, term: str) -> float:
        score = Levenshtein.normalized_similarity(target, term, score_cutoff=_MIN_SCORE)
        short, long = sorted((target, term), key=len)
        # Three letters appear inside too many words.
        return max(score, _CONTAINED_SCORE) if len(short) >= 4 and short in long else score


@dataclass(frozen=True, slots=True)
class PostExcerpt:
    """A name where a build's post uses it, with a few words on each side."""

    before: str
    name: str
    after: str

    @classmethod
    def find(cls, name: str, post: str) -> PostExcerpt | None:
        """The first use of `name` in `post`, ignoring case and spacing."""
        text = " ".join(post.split())
        found = re.search(re.escape(" ".join(name.split())), text, re.IGNORECASE)
        if found is None:
            return None
        before, after = text[: found.start()], text[found.end() :]
        if len(before) > _CONTEXT:
            before = "…" + before[-_CONTEXT:].partition(" ")[2]
        if len(after) > _CONTEXT:
            after = after[:_CONTEXT].rpartition(" ")[0] + "…"
        return cls(before, found.group(), after)
