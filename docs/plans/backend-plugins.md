# Feature contributions in Squid

Each process selects features from trusted Python code at startup. A feature
contributes typed values to a host. The host validates them and owns execution.
Each host has a separate contract and an explicit list of contributors.

| Host | Feature supplies | Host decides |
| --- | --- | --- |
| [Worker event consumer](../../squid/worker/events.py) | Subscriptions and handlers | Consumer identity, delivery, retry and acknowledgement |
| [Worker scheduler](../../squid/worker/app.py) | Job specifications | Supervision, health, wake routing and shutdown |
| [Suggestion catalogue](../../squid/bootstrap/suggestions.py) | Groups of source factories | Deployment availability, lookup and access checks |

A new contributor changes its implementation and the host's list. Keep
one-to-one dependencies in constructors. For example, a vote outcome handler
takes a vote reader and a build writer.

## Event subscriptions

Declare an event, its supported versions and the function to run together.
For example, the notification feature subscribes to submitted builds with
`Subscription("notifications", "build.submitted", frozenset({1, 2}), deliver)`.
Only `deliver` opens the notification service, using the current attempt's
`ActingContext`. The worker passes the compiled routes to
[DomainEventRunner](../../squid/core/events/dispatcher.py).

- Compilation rejects empty names, empty or nonpositive version sets and
  duplicate handler IDs within a consumer and event type.
- Handlers run in declaration order. Each subscription checks its own version
  set. Use `None` only for handlers that ignore the payload version, such as
  the vote handler that reloads the decision by aggregate ID.
- Unsupported versions reject the delivery. Other failures follow queue retry
  policy. A retry can repeat an earlier handler, so each handler must tolerate
  replay. Unrelated deliveries complete unless the runner requires a handler.
- A submitted build goes to both `core` and `build_embeddings` with independent
  claims and retries. [BuildEmbeddingService](../../squid/core/builds/application/embeddings.py)
  supplies the version sets for its routes and direct calls.

Adding a durable consumer also requires delivery provisioning and scheduling.
Drain or migrate outstanding work before removing a subscriber.

## Worker scheduling

[WorkerRuntime](../../squid/runtime.py) owns listeners, the topic bridge
factory, queue health and optional media factories. Bootstrap enables media
processing from configuration. Image mirroring and retained previews also
require a public base URL. Registering jobs opens no actor applications.
The media contributor binds the enabled factories, and each scheduled run
opens its own services. Each claimed attempt gets a separate actor.

A `WorkerJobSpec` declares its name, interval, operation, readiness policy,
first-run timing and optional wake source. The scheduler rejects duplicate
names, invalid intervals and unknown wake sources before starting any jobs.
Wake hints target the registered jobs that asked for them. Polling still
works without listeners. Only the core consumer requests event hints.
Embeddings follow their polling interval.

## Suggestion providers

Bootstrap selects an ordered tuple of functions per role. At invocation time
each function receives [Services](../../squid/bootstrap/__init__.py) and passes
the relevant dependencies to its providers. [SuggestionRegistry.of](../../squid/core/suggestions/application/registry.py)
checks source IDs once the groups have been bound. Cache data can be shared
across invocations, but providers retain actor-specific services.

- Workers need four enumerable form sources for submission validation and
  schematic inference. They expose no autocomplete interface.
- The API adds search, records, notifications, pending claims, static
  `starboard_settings` and other public or permission-gated suggestions.
- The gateway adds `starboard_names`, `permission_roles` and
  `permission_role_ids`. It must authorize the guild before supplying its ID.

Keep source visibility, permission nodes, required context and value types in
the provider declarations. Registration by itself never grants access.
