# How changes reach other subsystems

## Problem

Work that follows a change is queued three ways:

1. **Database triggers** fill derived-data queues: search projection, record recompute, door
   ranges, Discord sync and starboard sync.
2. **Domain events** (`domain_events`, delivered by `DomainEventService`) carry a few event types,
   such as `build.submitted` and `build.review_requested`, to the bot.
3. **Python** enqueues directly in a few repositories.

Build tables share [one trigger function](../../squid/core/persistence/postgres_entities/functions/enqueue_build_change.sql).
For a door timing edit, search and record recomputation receive the build ID.
Discord queues one refresh for the build and one for each linked vote session,
since review cards display a session. Each refresh can update multiple messages.

## Decision

Keep triggers for derived data held in the database, and keep domain events for things that
happen.

- A trigger sees every writer, including migrations and admin SQL, and queues in the writer's
  transaction. The queues coalesce repeated requests for the same resource. Workers
  read its current state, so two edits can reach all surfaces in a single refresh.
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

1. **Coverage.** Exercise the full path for representative edits. When a door loses a
   record, verify the new holder even though its build was never edited. For the
   remaining source tables, check which work an insert, update or deletion queues.
2. **Python enqueues.** List the places that enqueue derived-data work in Python. Move each into
   the trigger for its source table, or record why it cannot be there.
3. **Shared claiming.** Move the remaining self-locking queues (finalization jobs, media jobs,
   schematic preview publishing and media artifact publishing) onto `ClaimedRowQueue` where
   their lifecycle matches (claim, complete or fail by token). Finalization keeps its own retry
   rules, but should share claiming and fencing. Notification deliveries already moved.
