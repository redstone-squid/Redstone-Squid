# Category links on build and record pages

Build and record pages link to the builds that compete in the same record category, and build
pages also link to the published records for it. The build kind and the record kind and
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

Build and record detail responses carry the resolved filters. Build details also carry the
published record destinations for the category: one per edition the build has, all-time scope,
criteria in catalogue order. No new endpoint.

Links: **Builds in this category**; on build pages a link per published criterion, labelled by
edition only when the build has several. `RelatedLinks` counts become optional.

## Acceptance

For door and extender categories, `/builds` with the resolved filters returns the category's
`record_category_memberships` build IDs, ignoring deleted builds.
