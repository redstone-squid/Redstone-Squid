"""Score a normalized query word against an indexed vocabulary term."""

from rapidfuzz.distance import DamerauLevenshtein

from squid.core.search.domain.text import close_distance

# A nearby key is a plausible substitution. This is only a ranking hint, so
# another keyboard layout cannot exclude a spelling from consideration.
_KEYS = {
    key: (column + offset, row)
    for row, (offset, keys) in enumerate(((0, "qwertyuiop"), (0.25, "asdfghjkl"), (0.75, "zxcvbnm")))
    for column, key in enumerate(keys)
}
_NEIGHBORS = {
    (a, b)
    for a, (x, y) in _KEYS.items()
    for b, (other_x, other_y) in _KEYS.items()
    if abs(x - other_x) <= 1 and abs(y - other_y) <= 1
}


def spelling_quality(word: str, candidate: str) -> float:
    """Return zero for rejected terms and one for exact matches.

    Unrestricted Damerau-Levenshtein bounds the number of mistakes. Discount
    common errors only when scoring accepted candidates, so a series of cheap
    changes cannot turn an unrelated word into a match.
    """
    if word == candidate:
        return 1.0
    limit = close_distance(word)
    if not limit or not close_distance(candidate):
        return 0.0
    if candidate.startswith(word):
        return 0.65 + 0.33 * len(word) / len(candidate)
    if len(word) < 4 or abs(len(word) - len(candidate)) > limit:
        return 0.0
    distance = DamerauLevenshtein.distance(word, candidate, score_cutoff=limit)
    if distance > limit:
        return 0.0
    cost = min(distance, _typo_cost(word, candidate))
    return 1 - cost / max(len(word), len(candidate))


def _typo_cost(word: str, candidate: str) -> float:
    """Find discounts for repeated characters, nearby keys and adjacent swaps.

    Each row extends a query prefix by one letter. A swap consumes two
    letters, so only the last two rows are needed. Overlapping edits retain
    their unrestricted cost from Damerau-Levenshtein.
    """
    previous: list[float] = [0.0]
    for j, letter in enumerate(candidate):
        previous.append(previous[-1] + (0.3 if j and letter == candidate[j - 1] else 0.8))
    before = previous
    for i, a in enumerate(word):
        delete = 0.3 if i and a == word[i - 1] else 0.8
        current = [previous[0] + delete]
        for j, b in enumerate(candidate):
            insert = 0.3 if j and b == candidate[j - 1] else 0.8
            replace = 0.0 if a == b else 0.5 if (a, b) in _NEIGHBORS else 1.0
            cost = min(previous[j] + replace, previous[j + 1] + delete, current[j] + insert)
            if i and j and a == candidate[j - 1] and b == word[i - 1]:
                cost = min(cost, before[j - 1] + 0.4)
            current.append(cost)
        before, previous = previous, current
    return previous[-1]
