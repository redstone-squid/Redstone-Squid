# Feature contributions in Squid

Proposed design. Start with worker event subscriptions. Keep the existing API,
bot and worker processes, database and transaction boundaries. Each process
selects a fixed set of features from trusted Python code at startup.

The useful idea from [Owl plugins](https://github.com/odoo/owl/blob/master/doc/v3/owl/reference/plugins.md)
is that the feature that knows how to do work can also describe where it belongs.
For example, adding a notification event currently means editing both
[the worker's dispatch table](../../squid/worker/app.py) and
[the handler's version table](../../squid/worker/events.py). Forget the first
edit and the worker can acknowledge a delivery without sending a notification.

## What counts as a plugin?

A backend plugin is a function that returns typed contributions for a particular
host. Use ordinary imports and arguments. The host chooses the functions, checks
their combined output and publishes an immutable plan. No import side effects,
entry point scanning, shared base class or runtime installation.

| Host | Feature supplies | Host decides |
| --- | --- | --- |
| Worker event consumer | Subscriptions and handler | Consumer identity, delivery, retry and acknowledgement |
| Worker scheduler | Job specifications | Supervision, health, wake routing and shutdown |
| Suggestion catalogue | Factories for related sources | Deployment availability, lookup and access checks |

Each row has its own contract. A new contributor edits its implementation and
the host's explicit list. A new *kind* of contribution requires a host change.
Keep ordinary one-to-one dependencies in constructors. For example, a vote
outcome handler still takes a vote reader and a build writer. It cannot resolve
arbitrary features from a registry.

## First slice · subscriptions

Put the following small value type and compiler in `squid/worker/events.py`.
Use the existing `EventHandler` signature, which takes an event and the current
attempt's `ActingContext`. The examples describe proposed Python interfaces.

```python
@dataclass(frozen=True, slots=True)
class Subscription:
    handler_id: str
    event_type: str
    versions: frozenset[int] | None
    handle: EventHandler


def notification_subscriptions(
    notifications: Callable[[ActingContext], NotificationService],
) -> tuple[Subscription, ...]:
    async def deliver(event: DomainEvent, context: ActingContext) -> None:
        await notifications(context).materialize(event)

    return (
        Subscription("notifications", "build.submitted", frozenset({1, 2}), deliver),
        Subscription("notifications", "build.confirmed", frozenset({1, 2, 3}), deliver),
        Subscription("notifications", "build.denied", frozenset({1, 2, 3}), deliver),
        Subscription("notifications", "record_run.published", frozenset({2}), deliver),
        Subscription("notifications", "submission_draft.editor_added", frozenset({1}), deliver),
    )
```

The worker binds dependencies once. Only the body of a handler opens services.

```python
core = compile_handlers(
    "core",
    (
        *notification_subscriptions(lambda ctx: open_application(ctx).notifications),
        *vote_subscriptions(apply_vote_outcome),
    ),
)
```

Pass the result to the existing
[DomainEventRunner](../../squid/core/events/dispatcher.py). Keep
`build_embeddings` as a separate consumer. A submitted build goes to both
consumers with independent claim tokens, progress and retries. The plugin
cannot create a durable consumer by choosing a new name. That requires an
explicit change to delivery provisioning and scheduling.

1. Compile before starting jobs. Group by event type in declaration order.
   Reject empty names, empty version sets, nonpositive versions and duplicate
   (consumer, event type, handler ID) triples. Report both declarations. Two
   different handlers for one event are valid. Freeze tuples and the outer map.
2. Bind each subscription to a callable that checks its versions immediately
   before invoking that handler. Raise `UnsupportedEventVersionError` on a
   mismatch. Remove the parallel notification version table and pass-through
   handler in the same change. A version set belongs to one subscription,
   since consumers can evolve separately.
3. Reserve `None` for explicitly version-independent handlers such as the vote
   handler that reloads authoritative state by aggregate ID. For embeddings,
   first expose the version sets already checked by
   [BuildEmbeddingService](../../squid/core/builds/application/embeddings.py)
   as one shared definition used by both routing and direct calls.
4. Preserve sequential execution and completion after all handlers succeed.
   Unsupported versions reject the delivery. Other failures follow the queue's
   retry policy. Earlier handlers can run again and must tolerate replay.
   Unrelated events still complete. Preserve the runner's independent
   `required` check wherever configured. A compiler cannot detect an entirely
   omitted feature by inspecting only the features it received.

The acceptance check is a change to one subscription. Adding support for a
version should change both dispatch eligibility and validation with one edit.
Exercise the compiled routes in the existing worker event tests, including
the two consumers of `build.submitted`, rejection, retry and unrelated events.
Keep an independent expectation for which events should materialize. Deriving
the expected event list from the declarations would hide missing subscriptions.

## Lifetimes and failure boundaries

| Lifetime | May retain | Must release |
| --- | --- | --- |
| Process | Frozen plans, configuration, pools, shared caches and openers | Jobs first, then adapters and pools |
| Invocation | One `Services` graph for an `ActingContext` | References when that request, interaction or attempt ends |
| Transaction | Unit of work and repositories | On commit or rollback in the application service |

Compile synchronously without I/O. If validation fails, abort startup and
unwind the existing resource stack. Once running, let
[BackgroundTaskSupervisor](../../squid/runtime.py) own process work. No
per-plugin task groups that outlive the supervisor. Enabling or removing a
feature requires a restart. Drain or migrate outstanding durable work before
removing a subscriber that must process it.

Keep [role-specific application types](../../squid/runtime.py). Only bootstrap
sees the full [Services graph](../../squid/bootstrap/__init__.py). Never close
over an application opened during registration. In particular, a batch's
claim context differs from each delivery's attempt context. A retry opens
fresh services. The first slice retains the current cost of opening an
application for both acknowledgement and handling. If that cost matters,
share one lazy graph inside the attempt, never a process cache keyed by actor.

## Next candidates, independently shippable

**Scheduling.** Replace the synthetic `job-registry` actor in
`_build_job_specs` with process capabilities derived from the same configured
adapters that back the worker application. A media contributor returns a tuple
of existing `WorkerJobSpec` values. Include a runner only when available.
Validate unique names, positive intervals and all wake targets before
`start()`. Keep names, criticality, timing and health checks stable. Verify
that enumerating jobs opens zero applications with media enabled and disabled.
Keep listeners and the topic bridge on the process side of the boundary.

**Suggestions.** Keep [SuggestionRegistry.of](../../squid/core/suggestions/application/registry.py)
as the sole ID and metadata authority. Move the choice of provider groups from
[build_registry](../../squid/core/suggestions/infrastructure/catalogue.py)
to bootstrap. A role selects an ordered tuple of functions of type
`Callable[[Services], tuple[SuggestionSource, ...]]`. These small adapters
live in bootstrap and pass only the protocols each provider needs into core.
Only the functions are process-wide. Invoke them when constructing the
actor's suggestion service, then flatten and validate once for that service.
Source ID collisions are detected at binding time. Exercise both real role
lists with inert dependencies in the existing catalogue tests.

Split `guild_sources` so static `starboard_settings` stays in both roles.
Only the bot adds `starboard_names`, `permission_roles` and
`permission_role_ids`. Keep subscriptions and pending alias claims in both
production roles. Preserve permission nodes, value types, cache policy and
required context. The gateway must still authorize the guild. Supplying a
guild ID alone proves nothing. The worker installs no suggestion catalogue.

Stop after subscriptions if the next change only moves a list of imports.
Proceed when a contributor can remove a conditional dependency or a duplicate
declaration. Keep the three contracts separate until real implementations
show a common operation beyond iterating a tuple.
