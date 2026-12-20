# Add a build attribute

1. Put the field on [Build or its category subclass](../squid/core/builds/models.py).
   Decide its units and what `None` means. Write the [migration](new-migration.md)
   and include the value in [build history](models.md#record-build-history).
   Version the snapshot if an existing value changes meaning.
2. For values supplied by people or inference, extend the appropriate
   [spec](../squid/core/builds/domain/spec.py). Common fields map by name.
   In `models.py`, use `_SEQUENCE_SPEC_FIELDS` for tuples stored as lists and
   `_SPECIAL_SPEC_FIELDS` for custom conversions in both directions. Migrate
   stored JSON specs and pending edits if a field changes name or shape.
3. If the form asks for it, add the field to [the manifest](../squid/core/builds/form/manifest.py)
   and [bind the answer](../squid/core/builds/form/binding.py) to the spec. A change to the
   submit form bumps `CURRENT_SUBMISSION_SCHEMA_REVISION`, with a migration that moves stored
   drafts and queued submissions onto it.
   Use `copy_for_edit()` for previews. Check that clearing a value and leaving
   it untouched produce different [edits](edits.md).
4. With Docker running, check inserts and updates with
   `just test tests/integration/builds/test_build_round_trip.py`.

For timings, [define the field](../squid/core/builds/domain/timing.py) and
[its label](../squid/core/vocabulary.py). Search and Discord cards read
`Build.timings()`. Only entrance movement uses timing conventions. Record
[ranking order](../squid/core/records/domain/models.py) also determines how
to read older holder snapshots.

## Expose a field in the catalogue

Build listings, search and votes use [PublicBuildSummary](../squid/core/builds/application/queries.py).
Put detail-only fields on [BuildDetail](../squid/api/v1/schemas/builds.py).
Build and record lists and exports share [measurement bounds](../squid/api/v1/catalogue_parameters.py).

Run `just init-web` once and `just generate-api` when the response changes.
Commit the OpenAPI and SDK changes together. Follow the generated `buildsList`
call from [the server loader](../web/src/server/builds.ts) to [the page](../web/src/pages/builds/index.astro).

Update [the browser fixture](../web/tests/fixtures/api.ts) for `just dev-web`.
Use `just dev` to see the real response. Check the listing with
`bun run --cwd web vitest run tests/unit/builds-page.test.ts`.
