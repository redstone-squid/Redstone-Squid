# Git-owned reference data

If code gives a record behaviour, git owns its definition. Moderators own records that only
describe something. Today the official tags that titles depend on break this rule. Their
meaning is spread across four places:

- `tag_definitions` rows hold the key, name, `title_rank` and `edition`, and moderators edit
  them at runtime.
- `schema/seed.sql` holds the same rows, but only reaches fresh databases. Production gets
  hand-written migrations instead, such as `b2d47e9a6c13`, which guessed keys from names.
- `squid/core/tags/domain/keys.py` lists the tags that change titles and records.
- `squid/core/catalogue/domain/title_terms.py` maps labels by normalized display name, so
  renaming a tag loses its translation.

`tests/unit/tags/test_keys.py` checks `keys.py` against the seed file with a regex. Nothing
checks it against the live database.

## 1. Official tags in the repo

Declare official tags in one file per edition, starting with Java. Each entry gives the
stable key, kind, restriction type, title section, rank, record operator, Fluent label id and
traits. A trait is a behaviour code reads: `expansion`, `tileable`, `trapdoor`,
`floor_hipster` (with its orientation word), `implicit` (regular, which titles leave unsaid).

A sync step on deploy upserts these entries by `(edition, stable_key)`. The database still
owns ids, aliases, assignments, descriptions and user tags. Moderators can no longer edit the
fields the file declares, and only file entries carry traits. This means a tag created by a
moderator never changes titles or records.

Delete `keys.py`, `title_terms.py` and the tag section of `seed.sql`. Rules check traits
(`tag.has(Trait.TRAPDOOR)`), not key sets. Labels are looked up by stable key.

Stored titles record the revision of the data and grammar they were built from. When the
revision changes, stale titles are rebuilt automatically, so changing the grammar no longer
needs a reprojection migration.

## 2. Title grammar per edition

Move the door rules out of `RulesTitleFormatter` into a `TitleGrammar` protocol, with today's
rules as `JavaDoorGrammar`. This protocol covers section order, which terms titles leave out,
and special rewrites such as a floor hipster replacing the orientation. The formatter picks a
grammar from the build's edition. Bedrock gets its own grammar once its rules are known; until
then Bedrock builds use the Java grammar.

## 3. Builds excluded from records

Add an `excluded_from_records` trait and an official "Shitpost" tag that carries it. A build
with such a tag can be approved, listed and searched, but record candidate queries skip it.

## 4. Build credit status

Some builds have no credited builder. Store this as a credit status on the build, not as a
placeholder person, which would show up in profiles, leaderboards, holder lists and credit
claims:

- `credited`: the build has credits.
- `unattributed`: nobody should be credited, usually because the design is too obvious
  (a 1x1 door). Credits cannot be claimed.
- `unknown`: someone built it but the name is lost. A real builder may claim it later.

Screens show "Anonymous" or "Unknown" where a builder's name would go, including record
holder lists.
