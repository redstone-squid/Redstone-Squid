# Restriction tiers

Not started. Needed by the restriction pages (api-gaps item 108).

Most restrictions come in tiers: Super, Full, Semi and Quart Seamless; Super, Full and Semi
Sync; the hipster and flush tiers. A higher tier implies the lower ones. Only the expandable
family says so today, through `is_a` and code written for it alone.

## Storage

A build stores the tiers it claims, the most specific of each family. Implied tiers are
derived from `is_a`, never stored: stored copies would need to remember why they exist so an
edit can remove them, a backfill whenever a relation changes, and every title, chip, diff and
embed would filter them back out. Filters already follow `is_a` through
`TagRelation.subtype_ids`, and domain code reads `OFFICIAL_TAGS`.

## Records

A build competes in every subset of its stored restrictions
(`restriction_combinations` in `squid/core/records/application/restrictions.py`), so a Full
Seamless door never competes for the Semi Seamless record, even when it beats every Semi
Seamless door. Expandable doors get this right through special cases:
`_with_expansion_restrictions` adds Expandable, and combinations allow one expansion tag.

Make each family one choice group, holding the stored tier and every tier below it, as
`restriction_choice_groups` already does for value thresholds. `product` then picks one tier
per family, so no category names two tiers of one family. The expandable special cases go,
though inferring expansion from a door's parameterization stays.

Lower-tier categories will change holders. Publish the first recompute silently, as the first
frontier publication was, so followers don't receive a burst of old news as new records.

## Writes and choices

- Intake keeps the most specific tier when a submission names two of a family, from the bot,
  the web or the API.
- The submission form offers each family as one choice ("None", then the tiers in order), and
  the form schema says which tags form a family and in what order.
- Filter choices and counts include higher tiers, and say so in their labels.

## Steps

1. Declare the families as `is_a` chains in `squid/core/tags/official.py`, with their order.
2. Expose families on form options and filter choices.
3. Generalise the record choice groups and delete the expandable special cases.
4. Normalise intake, then recompute silently.
