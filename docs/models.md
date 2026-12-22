# Entities and persistence

A SQLAlchemy entity in `squid/core/<context>/models.py` or `models/` holds
both the stored fields and their behavior. Put queries and session access
in infrastructure. Keep services, repositories, transports and native
engines out of model imports. See [the entity rules](../tests/architecture/test_entities.py).

Compare IDs when two loads might refer to the same record. Entities use
object identity. An account's internal `account_id` is an integer. Public
schemas expose a UUID, named `public_account_id` where both are in scope
and `account_id` in public-only types such as `PublicBuildCredit`.

## Choose a transaction

Use the [factory on Services](../squid/bootstrap/__init__.py) that fits the
operation. Declare a narrow [unit of work protocol](../squid/core/unit_of_work.py)
with the repositories it needs.

| Operation | Factory | Lifetime |
| --- | --- | --- |
| Standalone query | `read_uow_factory` | PostgreSQL enforces a read-only transaction. |
| Write or row lock | `uow_factory` | Read, authorize, change and explicitly commit in one transaction. |

Repositories share the session. Pass the open unit of work to helpers,
including permission checks, so they see the same changes. Use a separate
scope per concurrent task. Run uploads, inference and rendering outside
transactions. Workers claim and complete in separate transactions, checking
the claim token, permissions and revisions again before publishing.

Tracked changes persist on commit. Replace JSON and array values so
SQLAlchemy detects edits. Commit ends repository access and leaving without
committing rolls back. Closing the scope detaches entities. Load everything
the caller needs before returning, since relationships reject implicit SQL.

For build lists and lookups use [`list_summaries` or `get_summaries`](../squid/core/builds/application/queries.py).
For a preview, `build.copy_for_edit()` copies the facts without the ORM state.
For user edits, follow [the edit handler guide](edits.md).

## Record build history

Open one [editing scope](../squid/core/builds/infrastructure/edit_scope.py)
per transaction before changing any build or its children. The scope
attributes every build write in that transaction, including writes through
other repositories. For example, after preparing and authorizing an edit
under the build lock, [`BuildFieldsEdit`](../squid/core/builds/application/edits.py)
saves the build with its operation ID.

```python
async with uow.builds.editing(
    actor=account_id,
    source="versioned_editor",
    correlation_kind="edit_operation",
    correlation_id=str(command.operation_id),
):
    await uow.builds.save(build)
```

The caller still commits. System work uses a named string actor. Lock multiple
builds in ID order. Helpers reuse the existing scope. PostgreSQL rejects a
second scope or a meaningful write outside one. Direct SQL writers use
[`begin_build_edit(jsonb)`](../schema/structure/public/FUNCTIONS/begin_build_edit.sql)
and `close_build_edit()` in the same transaction.

PostgreSQL [captures the original state](../schema/structure/public/FUNCTIONS/capture_build_edit.sql)
under lock and [compares it at commit](../schema/structure/public/TRIGGER_FUNCTIONS/finish_build_edit_trigger.sql).
A changed snapshot produces one `build_edit_history` entry for that build.
Consecutive edits share matching snapshots in `build_history_states`.
No-op saves and changes confined to leases, timestamps, embeddings or
revision counters leave no entry.

- Use [`uow.build_history.list_history(build_id)`](../squid/core/builds/infrastructure/history.py)
  for timeline metadata and `get_history_entry(build_id, entry_id)` for the
  detached before and after states. These internal queries can read deleted
  builds. Authorize the reader first.
- Keep history append-only. [Account deletion](account-deletion.md) redacts
  identifying credit data, including snapshots pending in that transaction.
- When [adding a build attribute](new-build-attribute.md), extend the
  [snapshot serializer](../schema/structure/public/FUNCTIONS/build_history_snapshot_v1.sql)
  and preserve older payloads. Decimal tag values are strings. Snapshots
  include attachment metadata and omit binary files and recomputable analyses.

## Check Minecraft compatibility

Claims and confirmed reports feed
[`build_compatible_versions`](../schema/structure/public/FUNCTIONS/refresh_build_compatibility.sql)
for search, filters and [record computation](record-computation.md).
A claim or report carries on to later releases only if it reached the newest
release when it was made, which saving a build marks on its claims as `onward`.
An assumed release points to the release it inherits from. An incompatibility,
exclusion or breaking release stops inheritance.

After verifying release dates in `versions.released_at`, use
`SELECT public.backfill_build_compatibility('Bedrock');` for the relevant
edition. [The backfill](../schema/structure/public/FUNCTIONS/backfill_build_compatibility.sql)
infers the release current at submission for builds that name the edition but
no release. New submissions without a release get the newest one when submitted.

## Older installations

When upgrading an installation that predates build history, pause writers
until all of them use editing scopes. The initial migration captures a
baseline for each existing build. It cannot reconstruct earlier edits.

The [Speed-Size Frontier migration](../squid/core/persistence/migrations/versions/2026_12_02_1840-e3fc8075a124_publish_speed_size_frontiers.py)
queues an initial rebuild. Once frontier titles exist, the old title
constraint blocks downgrade. Preserve those titles and publications in an
archive or restore a pre-migration backup before reverting.
