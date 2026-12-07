# Git-owned reference data

If code gives a record behaviour, git owns its definition. Moderators own records that only
describe something.

## Done: official tags

`squid/core/tags/official.py` declares every official tag, with the traits code reads
(`squid.core.tags.domain.official`). `python -m squid.core.tags.infrastructure.official sync`
writes the declarations into the database after migrations, and `export` prints a database's
official tags as declarations. Title and record rules ask the declarations for traits and
expansion kinds instead of hard-coded keys. Staff can add aliases but cannot archive official
tags.

The "Shitpost" showcase tag has the `excluded_from_records` trait: its builds are approved and
listed but never become record candidates.

## Remaining: production's tags

Production has official tags the seed data never had (animated restrictions such as Full Sync,
patterns such as Glass and Vertical Bar). Until they are declared, the sync refuses to run
there, so `deploy/compose.production.yml` still runs migrations alone. To finish:

1. Run `python -m squid.core.tags.infrastructure.official export` against production.
2. Merge its output into `official.py`, keeping the declared traits, expansion kinds and
   orientations.
3. Remove the tag names left in `squid/core/catalogue/domain/title_terms.py`, which then
   translate through the declarations.
4. Run the sync after migrations in the production migrate service.

## Later: title grammar per edition

Bedrock titles will need their own rules. Once those are known, move the door rules out of
`RulesTitleFormatter` into one grammar per edition. That also means deciding which edition
names a build that works in both.

## Later: build credit status

Some builds have no credited builder. Store a credit status on the build rather than a
placeholder person, which would show up in profiles, leaderboards, holder lists and claims:

- `credited`: the build has credits.
- `unattributed`: nobody should be credited, usually because the design is too obvious
  (a 1x1 door). Credits cannot be claimed.
- `unknown`: someone built it but the name is lost. A real builder may claim it later.

Screens show "Anonymous" or "Unknown" where a builder's name would go, including record
holder lists. Before building this, decide who may set each status, how submitters choose it,
and how someone claims an `unknown` build that has no credited name to claim.
