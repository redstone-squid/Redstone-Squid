# Naming Squid UI APIs

Check how the name reads at the call site. Use the same word for a concept
across the framework. Keep protocol spellings such as `discord.py`'s
`defer` and Python's `Mapping.items`.

## Sessions and messages

A [`SessionSpec`](../packages/squid-ui-discord/src/squid_ui/ext/discord/session_specs.py)
describes how to open a screen. A [`Session`](../packages/squid-ui-discord/src/squid_ui/ext/discord/sessions.py)
owns one opening, including its child messages. A `MessageRoot` manages
one Discord message. Choose the subject first, then name what the caller gets.

| Name | What it tells you |
| --- | --- |
| `SessionKey` | Which sessions share a name and scope |
| `AdmissionSpec.limit` | How many sessions can share that key |
| `SessionSpec.capacity` | How many users can join one session |
| `SessionSpec.quota` | How many sessions in the same domain one user can join |
| `MessageRootState` | Which component and presentation values to restore |
| `MessageRootSnapshot` | What the live message shows, its generation and whether an update is pending |
| `MessageRootInspection` | The snapshot plus details for DevTools, including middleware, subscriptions and histories |
| `SessionRecord` | The payloads saved by a durable session store |

Keep identity separate from permission to write. A `MessageAddress` gives
coordinates for links and diagnostics. A `DurableAddress` also records the
message mode for recovery. Editing requires an [`EditHandle`](../packages/squid-ui-discord/src/squid_ui/ext/discord/delivery.py),
which can expire while the address remains valid.

For configuration, use `Spec` for reusable settings, `Mode` for a fixed choice
and `Policy` for a decision the caller can customize. For example, an
`AdmissionSpec` contains a `CollisionPolicy` that selects which sessions
to replace when the limit is reached.

## Operations

- A component's `render()` describes the UI. [`MessageRoot.invalidate()`](../packages/squid-ui-discord/src/squid_ui/ext/discord/messages/root.py)
  marks it stale. `await root.refresh()` attempts delivery. Persistence
  `flush()` writes pending data.
- Use `permits()` for a yes or no answer. [`AccessPolicy.check()`](../packages/squid-ui-discord/src/squid_ui/ext/discord/access.py)
  returns an `AccessDecision`: `Allowed`, `Outsider` (refused unless the screen sends them
  something of their own), or `Denied` with an optional reason.
- A `HistoryResult` describes an undo or redo attempt. Its `HistoryResultStatus`
  tells you which case to handle, such as `APPLIED` or `CONFLICT`.
- Use `of` or `from_…` for alternate constructors, as in
  `ReversalPlan.from_commit(commit)`. `ScopeKind.resolve(context)` returns
  a different type, a `SessionScope`.
- [`DurableSessionStore`](../packages/squid-storage/src/squid_storage/sessions.py)
  uses `reserve` for a scope and `claim` for an existing record. Abandon
  a reservation or commit it to obtain a claim. Renew or release the claim.

## Similar names in different packages

| Use | For |
| --- | --- |
| `scene.Codec.dumps` / `loads` | JSON scene text |
| `DelimitedTopicCodec.encode` / `decode` | A topic's wire representation |
| Form field `parse` / `format` | User input and prefilled values |
| `TextField`, `TimeField`, `ChoiceField` | Form inputs |
| `primitives.Text`, `scene.Text` | A Discord text node and its rendered counterpart |
| `NavOption`, `MessageDestination` | A navigation choice and a place to send a message |
| `ProgressReporter`, `ProgressBar` | How an operation reports progress and how the UI displays it |

Use a prefix when it distinguishes real alternatives, as in `DiscordPyAdapter`.
If the namespace already says which layer owns the type, prefer `scene.Text`.
