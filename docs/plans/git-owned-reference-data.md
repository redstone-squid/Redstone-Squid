# Git-owned reference data

If code gives a record behaviour, git owns its definition. Moderators own records that only
describe something.

## Done: official tags

`squid/core/tags/official.py` declares every official tag, with the traits code reads
(`squid.core.tags.domain.official`). `python -m squid.core.tags.infrastructure.official sync`
writes the declarations into the database after migrations on every deploy, and `export` prints
a database's official tags as declarations. Title and record rules ask the declarations for
traits and expansion kinds instead of hard-coded keys. Staff can add aliases but cannot archive
official tags.

Record eligibility belongs to the build. Descriptive tags never exclude it from records.

## Remaining: leftover title terms

Remove the tag names left in `squid/core/catalogue/domain/title_terms.py`, which then translate
through the declarations.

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
