# Restriction tiers

Most restrictions come in tiers: Super, Full, Semi and Quart Seamless; Super, Full and Semi
Sync; the hipster and flush tiers. A higher tier implies the lower ones, declared through
`is_a` in `squid/core/tags/official.py`.

Records, filters and titles follow this. A build competes in its own tier and every tier below
it (`restriction_combinations` in `squid/core/records/application/restrictions.py`), filters
that don't match exactly also accept higher tiers, and titles name only the most specific one.

## Left to do

- The submission form offers each family as one choice ("None", then the tiers in order), and
  the form schema says which tags form a family and in what order.
- Filter labels say when higher tiers are included in their choices and counts.
