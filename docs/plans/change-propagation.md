# How changes reach other subsystems

## Problem

Work that follows a change is queued three ways:

1. **Database triggers** fill derived-data queues: search projection, record recompute, door
   ranges, Discord sync and starboard sync. There are 13 `enqueue_*` functions, about 400 lines
   of SQL.
2. **Domain events** (`domain_events`, delivered by `DomainEventService`) carry a few event types,
   such as `build.submitted` and `build.review_requested`, to the bot.
3. **Python** enqueues directly in a few repositories.

The build triggers were already merged into one function per source table
(`enqueue_build_change`), so the SQL is organised by what changed. Two problems remain. Few
of these functions have an integration test that shows a change queues the right work; the
todo list asks for one more than once. And five queues lock rows themselves instead of using
`ClaimedRowQueue`: finalization jobs, media jobs, notifications, schematic preview publishing
and media artifact publishing.

## Decision

Keep triggers for derived data held in the database, and keep domain events for things that
happen.

- A trigger sees every writer, including migrations and admin SQL, and queues in the writer's
  transaction. Search documents, record standings and Discord posts must follow every change, so
  triggers suit them. The queues coalesce by key (one pending sync per post), which an
  append-only event log does not.
- Domain events record individual facts, such as a submission needing review. Delivery is
  at least once. A later event can succeed while an earlier one awaits retry, so handlers
  must tolerate replay and check revisions when their effects depend on order.
- Python code does not enqueue derived-data work that a trigger already covers.
- Notifications already follow this split. The `core` event consumer turns events into inbox
  rows and queues one `notification_deliveries` row per DM. DMs stay a queue: one event fans out
  to many recipients, and each DM retries, dead-letters and survives account merges on its own,
  which one delivery per event and consumer cannot do.
- The event log is kept indefinitely. Consumers read earlier events as history, such as whether
  a build was confirmed before, so pruning would change their decisions.

## Phases

1. **Coverage.** For each `enqueue_*` function, add one integration test per source table: change a
   row and assert the queued work. Start with records, search and Discord sync, which have none
   now. This closes the matching todo item.
2. **Python enqueues.** List the places that enqueue derived-data work in Python. Move each into
   the trigger for its source table, or record why it cannot be there.
3. **Shared claiming.** Move the remaining self-locking queues (finalization jobs, media jobs,
   schematic preview publishing and media artifact publishing) onto `ClaimedRowQueue` where
   their lifecycle matches (claim, complete or fail by token). Finalization keeps its own retry
   rules, but should share claiming and fencing. Notification deliveries already moved.
