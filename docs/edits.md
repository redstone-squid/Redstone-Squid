# Edits, revisions, and history

Several features change stored records on behalf of a user and need to know whether
someone else changed the record first. Some of them also let the user undo the change,
and builds keep a permanent log of every change. These are separate mechanisms that
share vocabulary. This page defines each term and shows how the pieces fit.

| Term | Meaning | Where |
|---|---|---|
| Revision | A counter on a stored record that increases with every change | `revision` columns, `squid/core/edits/revisions.py`, `squid/core/edits/domain.py` |
| Edit | One change requested by a user, checked against revisions and committed in one transaction | `squid/core/edits` |
| Session history | The undo and redo stack of one open editor | `squid_ui.runtime.History`, `squid/bot/edit_controller.py` |
| Build history | A permanent log of every change to a build | `build_edit_history`, `squid/core/builds/history.py` |

## Revisions

A *revision* is an integer column on a record that changes on every write. Readers
remember the revision they displayed, and a writer sends it back as the *expected
revision*. If the stored revision differs, someone else changed the record in the
meantime, and the write fails with `RevisionConflictError` instead of overwriting
their change. Every stale-revision error derives from `StaleRevisionError`, which the API
answers with 412 `REVISION_CONFLICT`.

An *edit target* (`EditTarget`) names one versioned record, such as
`EditTarget("build", "42")`. Its `identity` string, `"build:42"`, identifies the target in session
history. A `Revision` pairs a target with a counter value.

Revisions advance in one of three ways:

- **Changed columns.** Most records use the `Revisioned` mixin, which sets SQLAlchemy's
  `version_id_col`. The ORM increases the counter on each flush that changes a column
  and adds the expected value to the `UPDATE`. A concurrent write then matches no row,
  which the unit of work and `flush_revision` report as `ConcurrentEditError`.
- **Child rows or direct SQL.** The mapper sees no change to the parent row, so the
  writer increases the parent's counter itself: `flush_revision` in edit handlers,
  `revision += 1` or `revision = revision + 1` in repositories.
- **Builds.** `Build` sets `version_id_col` in its own mapper arguments, because they
  also hold `polymorphic_on`. In addition, the build history trigger advances the
  revision at commit when the build's snapshot changed and nothing else advanced it.
  Code that must return the new revision before commit, such as edit handlers,
  still advances it explicitly.

Submission drafts start at revision 0 rather than 1 and do not use `version_id_col`.
Every draft writer advances the counter itself.

HTTP clients receive revisions as ETags such as `"build-42-r7"` and return them in
`If-Match` (`squid/api/revisions.py`). Most requests without `If-Match` apply to the
current record: the command carries a `LatestRevision`, and the handler reports
whatever revision it finds after locking the record. Staff profile clearing requires
`If-Match`; its review endpoint supplies the ETag.

## Edits

An edit moves through these steps:

1. A transport (a bot screen or an HTTP route) builds an `EditCommand`. It names the
   handler (`kind`), the expected revision of each target, and the requested values.
   Each command has an `operation_id`.
2. `EditExecutor.execute` opens a transaction and takes an advisory lock on the
   operation ID. If an `edit_operations` row already exists for that ID, the command
   is a retry: the executor returns the stored outcome instead of applying it again.
3. The handler's `prepare` locks the targets, checks permissions, and returns the
   values before and after the change with the current revision of each target. The
   executor rejects the edit if a revision differs from the command's expectation;
   for `LatestRevision`, any current value is accepted.
4. If the values differ, `apply` writes them and returns the new revisions.
5. The executor stores an `EditOutcome` (operation ID, actor, new revisions) in
   `edit_operations` and commits.

A newly executed command returns an `EditReceipt` containing its before and after values.
Replays return the stored outcome without a receipt. Receipts are kept only in memory;
the outcome table does not store old values.

Outcome rows expire after 24 hours. When no retained outcome exists, the executor
also rejects commands whose `issued_at` is more than 24 hours old. This protects retries of the original command
object, but HTTP creates a fresh command on each request. After retention expires,
an HTTP key can therefore start a new operation; clients must not assume indefinite
retry protection. The retention period is defined in `squid/core/replay.py`.

HTTP idempotency records, edit outcomes, and draft changes remain separate:

- HTTP idempotency retains whole responses for any participating route. Its request
  identity becomes the executor's operation ID on edit routes. Ordinary unhandled
  failures retain the redacted failure response, since the mutation may already
  have committed. Releasing that key would allow a duplicate write. Executor-backed
  failures remain resumable under the original operation ID.
- `edit_operations` commits an outcome in the same transaction as the edit.
- `submission_draft_changes` permanently records accepted changes. A matching retry
  returns the current draft snapshot, not the original result. Reusing the key with
  a different actor, revision, client identity, or operation batch is a conflict.

All three layers report conflicting key reuse as `IDEMPOTENCY_CONFLICT`. Staff
profile clears additionally retain actor and target IDs, operation IDs, revisions,
and timestamps in `profile_clear_audit`, without storing the cleared content.

If the commit fails in a way that may or may not have saved the change, the executor
raises `EditCommitUncertainError`. Retrying the same command is safe: it returns the
stored outcome if the first attempt committed and applies the edit otherwise. HTTP
clients retry with the same idempotency key. The bot does not retry; it drops session
history for the targets and reloads, so the user sees what was actually saved.

The handlers are registered by kind in `squid/bootstrap/__init__.py` (`Infrastructure.edits`).
Most are `FieldCommand` subclasses (`squid/core/edits/fields.py`), which edit the fields
declared by a Pydantic model on one record.

## Session history

Each bot editor that saves through the executor owns an `EditController`
(`squid/bot/edit_controller.py`). It stores confirmed receipts in a
`squid_ui.runtime.History` for the lifetime of the screen. A failed refresh or UI
rollback leaves a saved receipt available.

- Undo runs `receipt.undo(...)`, which writes the values from before the edit. Redo
  runs `receipt.redo(...)`, which writes the edit's values again. Both use the same
  handler as the original edit.
- Both expect the revision this controller last saw for each target. If someone else
  changed the record since, the step fails with a conflict instead of overwriting
  their change, and the controller drops its history for that record.
- A save that expects a revision other than the last one the controller saw means the
  record changed elsewhere and the editor reloaded. The save goes ahead, and older
  entries for the record are dropped, because undoing them would overwrite that change.
- A *final* edit, such as a deletion, cannot be undone. Saving it drops every entry
  for the same targets.

Forms with unsaved widget values keep a separate history of those values
through `track_local_edits` in `squid/bot/edit_history.py`.

### Removed files

Removing an attachment from a draft only marks the draft's reference as discarded, so
undo can restore it. Cleanup keeps any file that an open draft references, even
through a discarded reference (`draft_keeps_file`). Staged uploads, which are hidden
until an attachment edit accepts them, are kept the same way. Once a draft is submitted
or expires, files it no longer lists become deletable.

## Build history

Every change to a build and its child rows is recorded permanently in
`build_edit_history`, with snapshots of the build before and after
(`build_history_states`). PostgreSQL triggers capture the snapshots, so writes made with
SQL are recorded too.

A transaction that changes a build must first open a *build edit scope*
(`build_edit_scope`, usually through `uow.builds.editing(...)`) with a
`BuildEditContext` naming the actor and the kind of operation. The triggers reject build
changes outside a scope. Build history is independent of session history: undoing an
edit adds a new history entry rather than removing one.

## Other names that look related

- **Draft changes and schema revisions.** `submission_draft_changes` logs each accepted
  answer change so a client retry returns the same result. `schema_revision` is the
  version of the form a draft answers, not a revision counter.
- **Recalculation proposals.** Inferred corrections to an existing build, held for
  review (`squid/core/submissions/application/recalculation.py`). Their HTTP routes and
  table still use the older name "revision proposal".
- **Minecraft versions.** `squid/core/versions` handles the game versions a build works in.
- **Snapshots.** `squid/core/starboard/application/snapshots.py` holds detached copies of
  records that handlers compare before replacing.


## Who may edit

Credits are public attribution and grant nothing by themselves. Edit rights belong to
*maintainers*:

- A draft's maintainers are its owner and the editors the owner invites
  (`submission_draft_editors`). Invited editors change answers and files and can remove
  themselves. Owners and authorized staff can submit. Drafts that edit a published build
  cannot be shared.
- A build's maintainers are its submitter and the accounts linked to its `creator` credits
  (`Build.maintainer_account_ids`). Designer, layout, and contributor credits are
  attribution only. Maintainers receive the build's review outcome notifications.

Draft editors don't carry over to the build. Credit someone as a creator to keep them as
a maintainer after submission. Staff with `build.submission.edit` reach every draft and build.

Maintainers can change names, descriptions, and showcase tags directly, and can correct
pending submissions. Changes to other published facts go through a build edit vote.
Credits are reserved to accounts with `build.submission.edit`, which can apply other edits
directly too. Because only staff can change credits, staff also control who maintains a
published build.

A review retains the whole proposed patch and its base revision. A passing vote applies the
patch only if the author still qualifies and the reviewed revision and diff still match. The
API returns HTTP 202 with the current build, `review_vote_id`, and `review_url` when it queues a vote.
