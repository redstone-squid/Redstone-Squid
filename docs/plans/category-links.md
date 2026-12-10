# Category links on build and record pages

Build and record pages link to the builds that compete in the same record category, and build
pages also link to its records. The build kind and the record kind and
criterion are plain header text; navigation lives in `RelatedLinks` below the header.

## What "this category" means

The builds that compete in it, not builds classified identically:

- Restrictions: at least the category's restrictions, with higher tiers through
  `TagRelation.subtype_ids`. An unrestricted category adds no restriction filter.
- Patterns: the exact set, matching `type_ids` equality in record categories.
- Orientation, edition and release scope pass through.

A build page uses its most specific category: its full restriction set at its own opening. A
record resolves from its category, so a record without a holder links the same way.

## Filters

Every category dimension is an ordinary, removable `/builds` filter:

1. Door families: an exact opening also matches families with a supported or unresolved
   configuration there. Range openings ignore families.
2. Extenders: length bounds and orientation.
3. Legacy extender types: migrate `extender_type` text to pattern tags instead of filtering it.
4. Valued restrictions (custom tags only): a restriction filter value may carry a threshold,
   `slug:value`, compared with the tag's `record_operator`.

Category to filter resolution is one core function beside `CategoryIdentity`. A dimension that
cannot be expressed drops the link rather than pointing at a different set.

## API and web

Build and record detail responses carry the resolved filters as a `CategorySearch`, on build
pages one per edition the build has. No new endpoint.

Links: **Builds in this category**, and on build pages **Records in this category**: the records
grid at all-time scope with exact patterns and restrictions, so every criterion of that one
category sits in one row. Labels name the edition only when the build has several.

## Acceptance

For door and extender categories, `/builds` with the resolved filters returns the category's
`record_category_memberships` build IDs, ignoring deleted builds.
