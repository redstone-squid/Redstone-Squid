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
- [x] Implement the remaining record classes.
  - `FIRST`
  - `FASTEST SMALLEST`
  - `SMALLEST FASTEST`
- [ ] Add calculators and typed categories for entrances and utilities.
- [x] Add piston-extender create/update submission persistence.
- [x] Keep door and extender timings on the build and drop the `*_timing_variants` tables.
- [x] Record optional extender reset times. See `docs/plans/build-timings.md`.
- [x] Implement the fixed-size Door Rules title formatter.
  - Includes trapdoor rewrites, animated restrictions, named layouts, canonical aliases, and conflict diagnostics.
- [x] Add algebraic and minimal expandable-size title forms.
- [x] Add an animated restriction tag kind.
- [ ] Decide which general eligibility rules remain moderation responsibilities and which need structured evidence.
- [ ] Offer a non-rectangular opening shape in the door size filter.
  - Patterns such as "Circle" change the hallway but carry no metadata saying so, so the filter cannot tell them apart yet.
  - Once a pattern records its opening shape, add the value to `OpeningShape` and `door_opening_conditions`.

## Search

- [x] Connect a semantic candidate provider to the search backend, and process `search_embedding_queue` to embed
  projected documents.
  - See `docs/plans/completed/search-index-redesign.md`.
- [ ] Consider dynamic `tag:<name>` search fields so new projected filters do not require a field-registry code change.
- [x] Add live PostgreSQL integration coverage for exact, full-text, close-spelling, and RRF behavior.
- [x] Add autocomplete for field names, tag values, and record titles.
- [ ] Replace raw showcase qualifiers with parameterized tags.
  - Store metric kind, value, unit, display order, and evidence.
  - Consider Pareto-frontier calculation for builds with multiple showcase metrics.

## Record operations

- [ ] Persist failed computation attempts for auditing instead of only rolling back and retrying.
- [ ] Improve co-holder history from a linear predecessor chain to an explicit set-based transition model.
- [ ] Add moderation tooling for missing completion dates, timing evidence, volume evidence, and version support.
- [x] Add a friendly category selector for `/records lookup` instead of requiring a canonical base key and numeric IDs.
  - Staff pick an existing record by title or enter an opening and choose restrictions by name.
- [ ] Let record follows filter door sizes by range and shape, as listings do.
  - Follows still store exact `door_sizes` such as `3x3`; migrate them to `DoorOpeningFilter` bounds.
  - Decide how a range follow reads in its Discord filter summary.
- [ ] Add integration tests for record recomputation triggers, queue retries, advisory locking, and atomic activation.

## Observability

- [x] Add a Discord command and API endpoint to retrieve a logged error by its reference/correlation ID.
  - `squid/core/diagnostics/` stores every captured failure in `error_reports` with the traceback, the redacted
    context, and the log lines the process emitted under the same correlation ID. `/error <reference>`,
    `GET /v1/diagnostics/errors/{reference}`, and `squid errors show` all resolve it, gated on
    `diagnostics.error.read`.
  - The two paths no longer track separate reference schemes: `correlation_reference()` shortens to 12
    characters, which is already the width of the untraced fallback, and lookup accepts either width.
- [ ] Integrate Sentry (or wire up a real log/trace backend) instead of the current no-op `debug` exporter in
  `deploy/otel-collector.yaml`.
- [x] Let the worker and API processes use the human-readable log formatter in dev mode like the bot does.
  `development_mode` moved from `BotProcessConfig` to the shared `_ProcessSettings` base, and
  `configure_service_worker_logging`/`configure_api_logging` now take a `dev_mode` flag threaded from
  `resolved_config.development_mode`, matching `configure_bot_logging`.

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

- [ ] Give creator profiles a first-party surface outside the REST API. `GET /v1/accounts/{account_id}`
      is already unauthenticated, but nothing in `squid/bot/` ever calls
      `get_creator_profile`, so a public creator identity is unreachable from Discord.
  - Treating "who holds this creator credit" as staff-only information was a mistake: the profile is public data,
    and `accounts.public_account_id` exists to be shown.
  - Blocks naming the creator who holds a contested alias in the consent-verification UX: it only helps if the
    reader has somewhere to look the name up.
- [ ] Decide what account deletion does with indexed Discord messages. `messages` keeps their authors after the
      account is gone; see `docs/account-deletion.md`.

## Website

- [ ] Show qualifying records on door and extender build pages, including for builds that have
  never held a record. Use `GET /v1/builds/{build_id}/standings` for all-time standings or pass
  `release_id` for one release. Show the measurement gap with units and link to each holder.
- [ ] Add a shareable side-by-side build comparison using `GET /v1/builds/{build_id}/compare/{other_id}`.
  Let visitors compare with a holder from the standings or choose another build. Show opening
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
- [x] Freeze managed function and trigger SQL for migration replay. Older revisions use `pre_schema_audit_entities/`; newer revisions embed their definitions.
- [ ] Migrate primary keys from sequential integers to UUIDv7 and add human-readable slugs. This is an unowned,
      repository-wide backlog item, not part of an active implementation plan; assign an owner and migration plan
      before scheduling it. Once external users hold IDs and URLs, the work stops being only a schema change and
      becomes a data-compatibility project.
  - UUIDv7 keeps index locality while removing the enumerable, guessable IDs currently exposed through the REST API.
  - Slugs give stable, shareable URLs that survive re-keying; `permission_roles.slug` is the pattern to follow.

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
