# Adding a build attribute

1. Add the field once to `Build` or its category subclass in `squid/core/builds/models.py`. Define its type, default,
   units, and the meaning of `None`; add a short attribute docstring when useful. Create a
   [migration](new-migration.md) for the column and any backfill. Inserts and updates use the same entity;
   there is no domain-to-ORM field map to extend.
2. If people or inference supply it, add it to `BuildSpec` (or `DoorSpec`, `EntranceSpec`, `ExtenderSpec`) in
   `squid/core/builds/domain/spec.py`.
   Common fields map by name in both directions. Register list-backed tuple fields in `_SEQUENCE_SPEC_FIELDS`.
   For custom conversions, add the field to `_SPECIAL_SPEC_FIELDS` and handle both directions in `Build`. Inference,
   submission and editing all go through the spec, and the edit API takes the same names in `BuildChanges`.
   Stored specs and pending edits are JSON, so a renamed or reshaped field needs a data migration.
3. If the form asks for it, add the field to the manifest in `squid/core/builds/form/manifest.py` (a new
   submission revision) and pair it with the spec field in `squid/core/builds/form/binding.py`; editing,
   prefill, submission and the draft preview read answers through that binding. Expose it in Discord controls,
   rendering, or the API's read schemas. Review search projections, public summaries, embeddings, and
   record calculations if they use the field.
4. Extend the relevant behavior tests. `tests/integration/builds/test_build_round_trip.py` checks persistence
   across insertion and update; also cover omission versus clearing and retained payload compatibility where
   applicable. Run focused tests with `--no-cov`, `just typecheck`, and `git diff --check`.

Entities are tracked within an application unit of work and detached when its scope closes. Prepare build previews
with `copy_for_edit()`, then apply edits through the build service, which rechecks permissions and the expected revision
before committing. Replace JSON and array values when editing them so SQLAlchemy tracks the change.

When adding a persisted build attribute, include it in the explicit build-history snapshot serializer and test its
before/after values. Update the capture trigger if the attribute belongs to a new table or an explicit column allowlist.
Introduce a new snapshot schema version when changing existing payload meanings; historical snapshots remain immutable.
