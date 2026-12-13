# Headline records

Done, except the items under Later.

## Problem

A build qualifies for every subset of its restrictions, so it competes in roughly 2^k
categories for each criterion. How many records it holds says more about how it was tagged,
and which categories happen to exist, than about the build. Screens should stop showing it.

## Definition

Category C is **broader** than C′ when both have the same shape (kind, edition, opening or
length, orientation, patterns) and C's restrictions are a strict subset of C′'s, each value
threshold equal or looser: a larger `at_most`, a smaller `at_least`, an equal `exact`. Every
member of C′ is then a member of C, so a build that holds C for a criterion also holds C′ when
it qualifies for C′.

A build's record in C′ is a **headline record** when, in some scope where the build holds it,
the build holds no broader record for the same criterion. A build can have several headline
records, one per restriction trade-off, and all of its other records follow from them. Ties
don't count as holding, in either direction.

Restriction tiers ([restriction-tiers](restriction-tiers.md)) will make a lower tier broader than
a higher one; extend the comparison when they land.

## Computation

Whether a build's record is a headline record depends on other categories' results, which the
batch may not have recomputed. When X joins a broader category and beats B there, B's narrower
record becomes a headline record even though its own category wasn't affected.

So the flag belongs to the build–record pair. `replace_release_timelines` already compares
each changed title's current outcomes before and after. Every build that holds one of those
outcomes, before or after, is rechecked against all of its current results, in the same
transaction. The check only reads that build's own results, so a broader category always
exists when it matters: the build competes in it.

Results are stored in `record_headlines (build_id, title_id)`. A migration fills the table from
current results.

## Reads and screens

No screen, API field or bot message states how many records something holds.

- Build page: headline records first; other current and past records behind "More records".
  Related links drop their counts.
- Build cards: "Holds a record" when the build holds one.
- Creator: "N builds with records" replaces record counts; the records section lists headline
  records, without a count on its disclosure.
- Tag page: the records link has no count.
- Notifications: "New records" and "Records you follow were retired" name records instead of
  counting them.
- `/v1/stats`: `record_builds`, approved builds holding a current record, replaces `records`.

## Later

- Follows of broad scopes still notify for every record a build gains. Notifying only for
  headline records would cut most of that noise.
- Past records have no headline flag, because we don't know which broader records a build held
  at the same moment.
