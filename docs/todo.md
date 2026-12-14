# TODO

## Record rules

- [ ] Populate restriction implications and incompatibilities.
  - Examples include extender `SEAMLESS -> FLUSH`, restriction tiers, and skydoor incompatibilities.
  - Store them in `tag_relations` as `implies` or `incompatible` edges.
  - Apply the semantic closure when qualifying builds and generating category subsets.
- [ ] Store authoritative cumulative-volume measurements instead of deriving every volume from bounding dimensions.
  - Support hallway, frame, entity-hitbox, contained-volume, and other Door Rules exceptions.
- [ ] Implement expandable-volume records.
  - Store control-volume and per-layer expressions.
  - Store valid expandable domains.
  - Compare piecewise expressions and persist record-breaking ranges and co-holders.
- [ ] Add calculators and typed categories for entrances and utilities.
- [ ] Decide which general eligibility rules remain moderation responsibilities and which need structured evidence.
- [ ] Offer a non-rectangular opening shape in the door size filter.
  - Patterns such as "Circle" change the hallway but carry no metadata saying so, so the filter cannot tell them apart yet.
  - Once a pattern records its opening shape, add the value to `OpeningShape` and `door_opening_conditions`.

## Search

- [ ] Show when [ranking limits](observability.md#why-is-a-record-missing-from-search)
  cap a Discord record search. The results footer already uses `+` for other scopes.
- [ ] Consider dynamic `tag:<name>` search fields so new projected filters do not require a field-registry code change.
- [ ] Replace raw showcase qualifiers with parameterized tags.
  - Store metric kind, value, unit, display order, and evidence.
  - Consider Pareto-frontier calculation for builds with multiple showcase metrics.

## Record operations

- [ ] Persist failed computation attempts for auditing instead of only rolling back and retrying.
- [ ] Improve co-holder history from a linear predecessor chain to an explicit set-based transition model.
- [ ] Add moderation tooling for missing completion dates, timing evidence, volume evidence, and version support.
- [ ] Let record follows filter door sizes by range and shape, as listings do.
  - Follows still store exact `door_sizes` such as `3x3`; migrate them to `DoorOpeningFilter` bounds.
  - Decide how a range follow reads in its Discord filter summary.
- [ ] Add integration tests for record recomputation triggers, queue retries, advisory locking, and atomic activation.

## Schematic rendering

- [ ] Decouple on-demand bot rendering from automatic preview publication.
  - `SQUID_SCHEMATIC_RENDER_ENABLED` should gate renderer availability and `/build schematic render` without
    requiring a public API URL.
  - Make automatic preview publication explicit and require `SQUID_SCHEMATIC_RENDER_PUBLIC_BASE_URL` only for
    that publication path.
  - Remove the worker's direct dependency on API-shaped preview URLs; publish through an explicitly owned,
    reachable storage or delivery boundary.
  - Do not allow a placeholder URL to make a durable render appear successful while leaving Discord with a broken
    preview link.

## Creator identity

- [ ] Show the public creator profile in Discord. Link contested aliases to
  the current holder using `GET /v1/accounts/{account_id}` and the public ID.
- [ ] Decide what happens to indexed Discord messages when the author
  [deletes their account](account-deletion.md).

## Website

- [ ] Show qualifying records on door and extender build pages, including for builds that have
  never held a record. Use `GET /v1/builds/{build_id}/records` for all-time results or pass
  `release_id` for one release. Show the measurement gap with units and link to each holder.
- [ ] Add a shareable side-by-side build comparison using `GET /v1/builds/{build_id}/compare/{other_id}`.
  Let visitors compare with a holder from the results or choose another build. Show opening
  and closing times, volume, restrictions, and supported releases.
- [ ] Add an `Other` filter to the build catalogue and link to it from builds in that category.
- [ ] Serve the catalogue's content-hashed assets (`/_astro/*`) with
  `Cache-Control: public, max-age=31536000, immutable`, so repeat visits skip revalidating them.
  - Decide whether the shared Caddy gateway or the Astro Node server sets it; check what Caddy sends today.
  - Leave HTML, `sw.js`, the manifest, and unhashed files in `public/` on short or revalidated caching.
- [ ] Check whether the shared Caddy gateway already sends `Strict-Transport-Security`, so it is not set twice
  with different values; the web server sends `max-age=31536000` since `3a42b8cc8`.

## Migration and cleanup

- [ ] Remove legacy smallest-door tables, columns, functions, and triggers after the new projections have run in production.
- [ ] Remove compatibility reads from legacy description and timing fields after backfill verification.
- [ ] Plan a migration to UUIDv7 primary keys and shareable slugs. Account
  for IDs and URLs already in use before re-keying. See `permission_roles.slug`.

### Build description fields

Inventory from 4,773 live descriptions on 2026-12-07. Counts below are builds with the named
label. The examples also cover shorthand, formulas, and captions with no fixed label.

- [ ] **Timings.** `Opening:` (898) and `Closing:` (838) can fill full, visible, and directional reset
  timings. Map a seamless endpoint to visible time when it shares the measurement's start.
  Keep input delay, cooldown, and timing ranges in the description.
  Store one convention for the build's reported timings. To compare in newest terms, add 2 game
  ticks to oldest terms, subtract 1 from new or mid terms, and use newest or unknown as reported.
  Apply these offsets to full and visible opening and closing. Keep reset times as measured.
  The [exact-match cleanup](../scripts/deduplicate_build_timings.sql) found no standalone opening
  or closing values eligible for removal in the approved catalogue on 2026-12-10.
- [ ] **Dimensions and volume.** Backfill stated dimensions and `Reported volume:` (158) when the
  counting rule identifies the applicable figure. Remove a redundant inclusion note such as
  “including the floor” once that figure is stored. Preserve measurements for a different build.
  Queue cases with uncertainty about what to count, such as #2250's 40, 50, or 60 blocks.
- [ ] **Parameterized builds.** Fill existing branches with size, volume, and timing formulas,
  parameter bounds, and claimed record ranges where the source supports them. Queue cases whose
  formulas, sample measurements, or variants cannot be mapped faithfully.
- [ ] **Entities, components, and setup inventories.** `Entities:` (104), entity types and counts,
  minecart and mob breakdowns, required versus optional entities, component counts and exclusions,
  jukebox disc lists, and hopper ROM contents and order.
- [ ] **Other build metrics.** Density, throughput, capacity, function and input counts, block motions,
  and utility-specific measurements such as decay rate and half-life.
- [ ] **Build identity and restrictions.** Alternate names, categories, variant names, pattern and
  layout labels, and repeated wiring, animation, component, or operation restrictions.
- [ ] **Compatibility and operating conditions.** Edition and releases, mods and server settings,
  update suppression and other mechanics, initialization, input pulse or edge, location and
  direction dependence, unload or relog behavior, reliability, and variant-specific fixes.
- [ ] **Dates, revisions, and record claims.** Start, completion, achievement, and update dates,
  differences from earlier versions, outdated or broken markers, planned changes, previous
  records, ties, improvement deltas, and challenge results.
- [ ] **Credits, references, and world locations.** Byline, layout and ROM credits, thanks and
  inspiration, `Reference:` (80), bare URLs, and captions for schematics, demos, screenshots,
  documentation, related builds, and record evidence. Server addresses, plot coordinates,
  and teleport commands also appear in descriptions. Add an optional free-form display role to
  credits while keeping the existing category for bylines and creator search.
- [ ] **Generic note labels.** Review `Note:`, `Extra details:`, `Additional information:`,
  warnings, limitations, and feature headings for facts above. Keep the author's prose and
  verify the original posts before removing generated labels or migrating values.

Use the [review importer](../scripts/queue_build_description_reviews.py) to file volume and
expansion cases in the staff Reports inbox. Include the build revision, source excerpt, and
decision needed. Keep the excerpt on the build while the review is open.
