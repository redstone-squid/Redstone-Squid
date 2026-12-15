# Multilingual catalogue search

A query can combine a creator, dimensions, a tag in another language and a misspelled
word. For a build titled `🤖 ３×３无缝活塞门` by `Luminos`, the result for
`lumino 3x3 活塞门` can explain all three matches.

| Query | Field | Original text matched | How | Code-point range |
| --- | --- | --- | --- | --- |
| lumino | creator | Lumino | Prefix of Luminos | [0, 6) |
| 3x3 | title | ３×３ | Normalized dimensions | [2, 5) |
| 活塞门 | title | 活塞门 | Contiguous substring | [7, 10) |

The API returns original text and half-open spans. Both clients highlight those
spans in the matching field, or show an excerpt when the value is hidden or the
displayed translation differs. The web converts code-point offsets before slicing.

## Matching

[Text analysis](../../../squid/core/search/domain/text.py) examines each run of
characters independently. It preserves the locale of known translations. A Han
character shared between languages needs no language guess. Cross-language matches
come from indexed translations and aliases. There is no automatic transliteration.

- Normalize grapheme clusters with NFKC and case folding. Remove Latin accents,
  preserve kana voicing and Hangul syllables, and keep original source offsets.
  Treat dimensions, versions and tick counts as units. Digits prevent fuzzy matches.
- Index Han, kana and Hangul as individual graphemes and adjacent pairs in PostgreSQL.
  For `活塞门`, look up both `活塞` and `塞门`, then verify the sequence in one value.
  This rejects `活塞式塞门`. A single character uses its own posting. Each contiguous
  run counts as one clue. A space lets the user search for two independent runs.
- For ordinary words, [look up](../../../squid/core/search/infrastructure/vocabulary.py)
  prefixes and overlapping character pairs and triples in the vocabulary. Also
  check short transpositions directly. Keep up to 24 alternatives per word.
  Three letters allow prefixes only. Four to six allow one Damerau–Levenshtein
  edit, seven to ten allow two and eleven to 64 allow three. Repeated letters,
  nearby QWERTY keys and swaps get smaller ranking penalties. Free text can also
  join or split adjacent words when the vocabulary supports the alternative.

A group of 3–32 distinct, space-separated free-text clues needs at least 60%
coverage, rounded up. Require every clue containing digits and at least one
descriptive clue if present. Shorter and longer groups require every clue.
Use explicit `AND` for required terms or quotes for an exact sequence within one
value. Field filters and exclusions retain their Boolean meaning. Saved searches
require all implicit terms and still accept prefixes and spelling variants.

## Ranking and cost

The [SQL compiler](../../../squid/core/search/infrastructure/compiler.py) applies
visibility, field constraints and coverage before lexical candidate limits. Counts,
histograms and explicit sorts use the full predicate. Relevance pages draw from
up to 200 candidates per branch for full text, record headings and optional semantic
search. Exact headings enter the full-text pool first.

[Ranking](../../../squid/core/search/application/ranking.py) scores the same
occurrences that the clients display. This BM25F variant uses fixed reference
lengths per field weight and takes the best contribution per field and clue.
Repeated translations cannot stack. Coverage, spelling quality, word order,
whole values and headings affect the final score. For 2–16 distinct clues, the
backend estimates rarity from visible document counts across spelling alternatives.
Other queries use equal clue weights.

## Upgrading an existing catalogue

1. Stop the old projection workers before applying migration `5ef37fb6461e`.
   They cannot populate the new required vocabulary column.
2. Apply the migration and deploy the updated readers and workers. It queues
   existing documents for refresh, clears the spelling vocabulary and drops the
   title trigram index. It leaves the `pg_trgm` extension installed.
3. Allow the worker to rebuild in place. Search and suggestions have incomplete
   coverage during this interval. Check `search_projection_queue` for pending and
   dead jobs, then verify mixed-script queries and the original matched strings.
   A downgrade also queues a refresh and requires the corresponding worker.
