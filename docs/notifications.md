# Notification system

A write records a fact where it decides a transition occurred. For example, a settings edit calls
`await uow.emit(GuildVotingChanged(guild_id))` once when voting settings change. PostgreSQL commits the
state, event, and consumer deliveries together. A subscriber registers its async callable under the
event name in its consumer's handler map. Workers poll for deliveries even when a wake notification is lost.

## Delivery guarantees

- Events and Discord DMs are delivered at least once and may be observed out of order across replicas. Consumers
  re-read authoritative state and materialization uses stable source keys, so retries are idempotent and stale events
  are harmless.
- Domain-event claims use database timestamps, UUID fencing tokens, and separate claim counts. Unsupported schema
  versions are rejected directly to the dead-letter state rather than retried as transient failures.
- Discord DMs also use database-clock UUID claims. Ambiguous network failures are retried and can rarely produce a
  duplicate. The persisted Discord nonce is a best-effort short-window deduplication hint, not an exactly-once
  guarantee. Discord `Forbidden` responses suspend only the DM channel until the user re-enables it.
- Each worker processes at most 20 DMs per pass, claiming each immediately before sending so later deliveries do
  not wait under an aging claim. Discord user lookup and sending share a 30-second timeout; timed-out requests
  follow the normal retry policy. Shutdown cancellation leaves the claim to expire without counting a failed attempt.

The optional `SQUID_DATABASE_LISTENER_URL` must point directly at PostgreSQL and support long-lived `LISTEN`
connections. `SQUID_DATABASE_URL` may continue to use the normal application pooler. Compose defaults it to
`SQUID_DATABASE_URL`. Domain events and the schematic, render, media and finalization queues listen on it. Without
one, polling alone gives the same correctness, adding up to each job's poll interval of latency.

## Event contracts

The envelope contains `event_type`, `schema_version`, aggregate identity, occurrence time, and a JSON payload.

| Event | Version | Purpose |
| --- | ---: | --- |
| `build.submitted` | 2 | Staff/owner moderation alert |
| `build.edited` | 1 | Refresh the missing build vector after a content edit |
| `guild.voting_changed` | 1 | Recalculate weights on open votes |
| `build.confirmed` | 3 | Maintainer outcome and first-confirmation creator subscriptions |
| `build.denied` | 3 | Maintainer outcome |
| `record_alias.changed` | 1 | One digest per account for changes to records followed through a moving release alias |
| `record_run.published` | 2 | Records whose holders changed, and records that retired or came back |
| `submission_draft.editor_added` | 1 | Invite a new draft editor, unless they were removed or the draft left editing first |
| `vote_session.closed` | 1 | Existing vote outcome processing |
| `conversation.entry_added` | 1 | Staff messages and decisions to the submitter; the submitter's messages to staff, inbox only, latest per conversation |

The first batch to publish any record of a kind is a baseline and sends no notifications. Later batches group every
record a build newly holds, including revived records, into one notification per recipient. Followers of a retired
record, by its ID or a matching filter, get one notification listing the records that retired.

## Consent, preferences, and subscriptions

Notification consent is independent from Minecraft account-linking consent. Web inbox and Discord DM channels both
default off, and can be changed independently through REST or the slash-only `/notifications` command group.
Disabling DMs cancels pending sends; enabling them later does not release a surprise backlog.

Subscriptions may target:

- a creator (`creator_id`, a public account UUID), which groups every public alias claimed by the same account;
- a record (`record_id`), which survives rules revisions and recomputation; or
- a structured record filter with optional build-kind, base-title, version-scope, tag-presence, and exact tag-value
  predicates. Omitted fields are wildcards.

The REST surface is under `/v1/accounts/me/notifications`. It exposes notification consent/preferences, subscription
CRUD, a cursor-paginated inbox, and read acknowledgements. Subscriptions carry a readable label, site link, and
localized filter summary. Inbox items carry a payload typed by kind, which names builds by their current title. Record gains list only [headline records](plans/headline-records.md) among those gained together, since the rest follow from them. A case notification and a staff decision's outcome carry the entry: its text, reason codes and author, who is null when staff signed as Staff. Staff
inbox entries are authorization-checked on every read and DM claim, so revoking a global-administrator grant removes
access to already materialized staff alerts. Configured owner IDs remain staff recipients.

Inbox notifications are retained for 90 days by default; the runtime setting `notification_retention_days` controls
the window. Their source events are kept, because materialization reads earlier events, for example to notify
followers only on a build's first confirmation. `SQUID_NOTIFICATION_PUBLIC_SITE_URL` controls links in DMs.

DMs use the language chosen in personal settings, else the one the recipient's Discord client reported when they last
used the bot, else English. Only approved builds show an image.
