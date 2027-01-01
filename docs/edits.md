# Edits, revisions and undo

An editor shows build 42 at revision 7. While its form is open, a second
editor saves revision 8. The first form must still send 7 when it saves,
even if the screen behind it has refreshed. The user can then reload and
decide whether their edit still makes sense.

## Save what the user reviewed

- **Discord** — call [`controller.bind(BUILD_EDIT, EditTarget.build(42), 7)`](../squid/bot/edit_controller.py)
  when opening the form. Keep the binding and call `await binding.save(values, label)`
  on submit. Use `bind_many` for several targets.
- **HTTP** — send the [ETag](../squid/api/revisions.py) unchanged, for example
  `If-Match: "build-42-r7"`. A stale revision returns 412 `REVISION_CONFLICT`.
  Omitting the header usually requests `LatestRevision`, which accepts the
  current state under lock. Changing a build's category and clearing an account
  profile require the header and return 428 without it.

Both paths submit an [`EditCommand`](../squid/core/edits/domain.py) with a
handler kind, expected revisions, requested values and a unique operation ID.
Keep the same ID across retries.

## Add an edit handler

For a single record, start with [`AccountProfileEdit`](../squid/core/accounts/application/edits.py).
[`FieldCommand`](../squid/core/edits/fields.py) takes a Pydantic model of
editable fields, an authorization check and an `Aggregate` that locks, reads
and flushes the record. Override `capture`, `validate` or `write` for domain
rules. Register the handler by kind in [`Services.edits`](../squid/bootstrap/__init__.py).

For several records or a custom workflow, implement the
[`EditHandler` protocol](../squid/core/edits/application.py).

1. In `prepare`, lock targets in a stable order and check permissions, including
   for a no-op. Return every current revision and the before and normalized
   after values. The executor checks the caller's expectations.
2. In `apply`, write the prepared values, flush and return every resulting
   revision. The executor skips this step if the values match. A real change
   must advance at least one revision and none may decrease.
3. Leave the commit to `EditExecutor`. It stores the outcome in
   `edit_operations` in the same transaction.

[`Revisioned`](../squid/core/edits/revisions.py) lets SQLAlchemy check and
advance a row's revision on flush. For a child-only change, use
`flush_revision` under the parent lock. Direct SQL writers must also advance
the parent. The [build history trigger](models.md#record-build-history)
can do this at commit, too late for handlers returning the new revision.
Draft revisions start at zero and draft writers advance them explicitly.
A draft's `schema_revision` identifies the form it answers.

## Retry a save

On `EditCommitUncertainError`, retry the same command or HTTP idempotency
key. The executor locks the operation ID and checks for a committed outcome
before running the handler. Reusing an ID for a different request or actor
can produce `IDEMPOTENCY_CONFLICT`.

| Stored record | What a matching retry returns |
| --- | --- |
| [HTTP idempotency](../squid/api/idempotency.py) | The saved response. Ordinary failures can be retained if the write might have committed. An uncertain executor-backed edit remains resumable. |
| [Edit outcome](../squid/core/edits/application.py) | Revisions and result flags. The before and after values live only in the original in-memory receipt. |
| [Draft answer change](../squid/core/submissions/application/drafts.py) | The current draft snapshot, even after later edits. |

HTTP responses and edit outcomes have a [24-hour retention window](../squid/core/replay.py).
An expired command without a stored outcome is rejected. A new HTTP request
creates a fresh command, so the same key can start another operation after expiry.

## Undo a saved edit

`EditController` keeps receipts for one open editor. It accepts a receipt
before refreshing, so a failed refresh or UI rollback leaves a confirmed
save undoable. Undo and redo submit new authorized commands against the
controller's last known revisions. Each successful reversal adds to the
[build history](models.md#record-build-history) when it changes a build.

A failed reversal, a final change such as deletion, or saving after another
editor's change invalidates history for the affected targets. On an uncertain
save, Discord drops that history and reloads. A toolbar click that waited
behind a newer save leaves its receipt intact. For unsaved widget values
use [`driver.track`](plans/squid-ui-history.md#track-a-mounted-widget).

Removing a draft attachment marks its reference discarded. An open draft
[keeps discarded and staged files](../squid/core/media/infrastructure/references.py)
so undo can restore them. After submission only listed files remain protected
by that draft. Expired drafts retain none.

## Who may edit a build

A draft owner can invite editors to change answers and files. Only the owner
and authorized staff can submit. Drafts that edit builds cannot be
shared. Draft invitations end at submission.

The submitter and accounts linked to `creator` credits maintain the build.
Designer, layout and contributor credits give attribution only. The
[edit policy](../squid/core/builds/domain/edit_policy.py) decides what happens.

- Staff with `build.submission.edit` can apply changes directly. Only staff
  can change `extra_info`, or the credits of a pending build.
- Maintainers can correct pending submissions and directly change
  `display_name`, `description`, `showcase_tags` and `details_verified`.
  Other changes to published facts, including credits, go to a vote.
- Editing a pending build, as staff or as its maintainer, restarts its review vote. While staff
  wait for requested changes, only the maintainer's or submitter's edit does.
- The suggestion workflow lets other submitters propose changes to approved builds.

A credit can nominate an account. Approving a pending build links the account.
On a published build, a staff edit or an approved proposal links it when saved.

When [the build API](../squid/api/v1/builds.py) queues a vote it returns 202
with the current build, `review_vote_id` and `review_url`. A passing vote
[applies the patch](../squid/core/builds/application/services.py) only if the
author still qualifies and the base revision and exact changes still match.
