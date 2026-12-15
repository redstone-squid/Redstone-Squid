# Multilingual catalogue search

Proposed design for free text, field searches and title suggestions. Keep PostgreSQL and
the existing projection worker. Use one analyzer in Squid for indexing, queries and
highlighting. Detect scripts within each value so a single query can mix languages.

## What a result should explain

Suppose a build has the title `🤖 ３×３无缝活塞门` and credits `Luminos`. A search for
`lumino 3x3 活塞门` should explain three matches.

| Query | Field | Original substring | Method | Python span |
| --- | --- | --- | --- | --- |
| lumino | creator | Lumino | Prefix of Luminos | [0, 6) |
| 3x3 | title | ３×３ | Exact after normalization | [2, 5) |
| 活塞门 | title | 活塞门 | Contiguous substring | [7, 10) |

The same title matches `门`, `活塞` and `无缝`. A query for `无缝门` needs those characters
together. Users can enter `无缝 门` to search for two independent clues. A quoted phrase
stays within one field value. An English term such as `seamless` can match an indexed
English rendering or alias. Keep the existing translated title values and labels.
Show the actual matching translation when the displayed title differs.

## Analysis contract

Extend [domain/text.py](../../squid/core/search/domain/text.py). Produce an ordered
sequence of units for each original value. Each unit carries its kind, comparison key,
position and half-open source span. Preserve the field, value ordinal and optional
holder build ID on the containing value. The query also keeps the original range
of each clue. Indexing can discard spans after analysis.

1. Iterate [extended grapheme clusters](https://docs.python.org/3.15/library/unicodedata.html#unicodedata.iter_graphemes)
   with Python 3.15's `unicodedata.iter_graphemes`. Normalize each cluster with NFKC
   and case folding. Remove accents only on Latin bases. Map every expanded unit
   back to the whole source cluster. Preserve Japanese voicing and composed Hangul.
2. Recognize dimensions, versions and timings before general word splitting. Use
   existing domain parsers for valid forms. Map `３×３` to `3x3` and keep `1.21` distinct
   from `1.2`. Preserve identifiers such as `Steve42`. Never correct a protected number.
3. Group Han, hiragana, katakana and Hangul into contiguous runs. Keep mixed Japanese
   runs together, including prolonged sound marks. Use Unicode script properties
   and [Script_Extensions](https://www.unicode.org/reports/tr24/) for shared characters.
   A change between a run and a Latin word or dimension starts a new clue.
4. Emit one positional unit per CJK grapheme and one per ordinary word or protected
   token. Keep run boundaries for adjacency. Preserve the current treatment of
   punctuation between words. Whole-value keyword equality uses a separate normalized
   key and never expands substrings, prefixes or spelling variants.

A CJK run is **one query clue** even when it emits several units. Splitting it into
independently optional characters would let a door match almost any query ending in
`门`. Keep the ASCII fast path only if it emits the same units as the general path.

## Two lookup problems

| Lookup | Indexed data | Candidate search | Verification |
| --- | --- | --- | --- |
| CJK substring | Field values and document vectors | All adjacent pairs, or a single character | Ordered contiguous units in one value |
| Spelling of a word | Distinct vocabulary terms | Prefix or overlapping character grams | Prefix comparison or weighted edit distance |

### CJK runs go directly to documents

Extend [index_document](../../squid/core/search/infrastructure/documents.py) to emit
typed lexemes into the existing GIN-indexed vectors. Encode them unambiguously so a
literal word cannot impersonate a generated key. For `活塞门`, emit three positions.

| Position | Character | Pair starting here |
| --- | --- | --- |
| 1 | 活 | 活塞 |
| 2 | 塞 | 塞门 |
| 3 | 门 | — |

Pairs share the first character's position. Never form pairs across separators, field
values, translations or holders. Keep the existing gap between values. Retain the
original text and the ordered normalized units per value for verification. Keep long
runs out of the spelling vocabulary.

For `活塞门`, intersect postings for `活塞` and `塞门`. Check the contiguous sequence
before applying any result limit. A value containing `活塞式塞门` passes the pair lookup
and fails verification. For `门`, use the character posting directly. For mixed phrases
check the complete ordered sequence, including ordinary words and protected tokens.

Use the document vector for cheap membership tests. Verify against one value's ordered
units in SQL, including shared record restrictions resolved through their tag values.
Store units as a delimiter-safe sequence of typed keys so SQL can test a bounded
substring without parsing user regular expressions. Encode run breaks explicitly.
Use a separate key for each regular word, so `door` cannot match inside `trapdoor`.
This also avoids depending on truncated tsvector positions for long descriptions.
Use the same sequence in Python to locate occurrences and recover original spans.

### Spelling alternatives go through the vocabulary

Use exact and indexed prefix lookups on `search_terms`. For longer words, start with
a deduplicated `text[]` of character bigrams and trigrams per term and a standard
[GIN array index](https://www.postgresql.org/docs/current/gin.html). Retrieve overlapping
terms with `&&`, then evaluate weighted Damerau–Levenshtein once per distinct pair.
Keep exact matches even when the fuzzy candidate budget fills up.

Gram overlap can miss short transpositions such as `form` → `from`. Generate adjacent
swaps directly for short words and batch their exact lookups. Compare candidate recall
and cost against exhaustive vocabulary scoring before fixing limits. Keep prefix and
spelling scores separate. Skip keyboard costs for CJK. Initially support exact CJK
substrings and curated aliases. Pinyin, kana readings, simplified/traditional conversion
and Korean initial consonant search need separate relevance examples.

## Execution and ranking

The parser preserves the difference between adjacent free text and explicit Boolean
operators. The planner groups units into clues and attaches verified alternatives.
Keep quoted phrases, exclusions, field constraints and explicit Boolean structure
mandatory. Treat dimensions in free text as required exact clues by default.

- The SQL compiler decides which documents qualify. Apply visibility, holder constraints and the
  planned minimum number of satisfied clues before candidate limits. Reuse this
  predicate for counts, histograms, explicit sorts and exports. Keep saved searches
  strict. Counts cover eligible documents, while relevance pages can be bounded.
- The matcher locates occurrences in eligible values. For each match retain the query
  range, source identity, original string, spans, method and quality. Only successful
  Boolean branches contribute. Grouped results retain the contributing record and
  holder. Give the same evidence to the ranker and both clients.
- Score each clue once. For BM25F count occurrences of the verified substring in each
  field. Count positional units for field length, excluding generated pairs. Deduplicate
  repeated labels and aliases. Use document frequency of the rarest constituent pair
  as an initial upper bound on a long substring's frequency. Use character frequency
  for a single character. Measure this approximation against actual substring counts.
- Discord slices original Python strings. The web converts code-point offsets before
  slicing JavaScript strings. A preceding emoji must never shift the highlight.
  If a refreshed title differs, show the indexed excerpt instead of reusing its offsets.

Both [search suggestions](../../squid/core/search/infrastructure/repository.py)
and [catalogue autocomplete](../../squid/core/suggestions/infrastructure/repository.py)
should use the same analyzer on title values, including translated titles. Preserve
exact identifier lookup and visibility. Prefer whole titles, then prefixes, contiguous
substrings and spelling alternatives. Deduplicate by resource.

## Rollout and checks

1. Capture current results for mixed queries and extend the existing SQL/explainer
   agreement check. Include `ピ` versus `ヒ`, decomposed `ピ` versus `ピ`, `문` versus
   decomposed `문`, mixed dimensions, repeated pairs, split values and tied holders.
   Check the source slices in the example above.
2. Version the stored analysis. Build a parallel projection from the same source
   values, update both versions on writes and backfill through the worker. Include
   the analyzer version in the projection hash. Reuse embeddings when their input
   stays the same. Verify coverage and compare results before switching readers.
3. Measure recall at 10, candidate recall before ranking, p95 latency, index size and
   refresh cost on a catalogue snapshot. Include frequent one-character queries,
   long descriptions and short typos. Compare array GIN with a gram posting table
   only if vocabulary lookup is a bottleneck.
4. Switch search and suggestions together. Retain the old projection for rollback
   until parity checks pass. Remove the old title trigram index after migrating
   both suggestion queries. Check other database dependencies before retiring
   `pg_trgm`. The current main search already works independently of it.
