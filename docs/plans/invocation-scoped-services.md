# Bind services to one invocation

## Problem

Each process builds its services once, so every method takes `context: ActingContext` and
forwards it to the services it calls. Persistence attribution and impersonation auditing do not
receive it at all: they read a context variable that `@application_operation` and 136
`with context.scope()` blocks bind on every call. Forgetting either type-checks and silently
drops attribution. A test run showed upload handlers, the bot error wrapper, reaction shards and
screen loaders all reaching services with a different ambient context, or none.

An invocation has exactly one acting context. Bind it once, when the invocation's services are
built.

## Design

**Infrastructure** lives for the process: configuration, the database engine, HTTP and Discord
clients, the embedding model, the artifact store, codecs, the schematic worker pool, the media
processor, the permission rule cache and epoch watcher, and every cache that must outlive a
request. It holds no identity. It replaces `_ServiceGraph`'s process half.

**Application** lives for one invocation. It is built from infrastructure and an
`ActingContext`, and builds each service lazily with `cached_property`:

```python
class Application:
    def __init__(self, infra: Infrastructure, context: ActingContext) -> None: ...

    def uow(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self.infra.sessions, self.context, ...)

    @cached_property
    def builds(self) -> BuildService:
        return BuildService(self.context.effective, self.uow, locks=self.infra.build_locks, tags=self.tags, ...)

    def acting_as(self, context: ActingContext) -> Application:
        return Application(self.infra, context)
```

Services drop `context` from every method, and only the parts that use identity receive it:

- The unit of work takes the full `ActingContext`. It binds work attribution and counts
  impersonated commits, so it is the only reader of the operator, session and invocation ID.
- Services that authorize or act on the caller's behalf take `actor: Actor`, the effective
  principal. Today about 220 of the context reads are `context.effective`.
- Services that do not care who calls, such as versions, tag lookups and storage, take only their
  bound unit-of-work factory. About half of today's services only forward the context.
- The few impersonation and audit operations that compare operator and effective identity take
  the context explicitly.

Worker-only services accept a `WorkerActor`, replacing `context.require_worker()`.
`UnitOfWorkFactory` stays a no-argument callable, so test fakes are unchanged.

Each process gets its own application class exposing only that process's capabilities, as
`ApiServices`, `BotServices` and `WorkerServices` do now. The runtime holds the infrastructure
and opens an application per invocation:

- The API's authentication middleware builds the application from the caller and exposes it as a
  Litestar dependency.
- The bot builds it when it resolves the actor for an interaction, gateway event or route.
- `worker_execution` yields one per delivery or periodic run.

Switching identity mid-flow is explicit: `app.acting_as(ActingContext.worker(...))`. Verified
enrichment, now `ActingContext.for_actor`, becomes `app.acting_as(app.context.with_actor(actor))`.

`current_acting_context` stays only where something is truly ambient, such as log capture and
locale resolution, and only edges set or read it. `ActingContext.scope()`,
`ActingContext.current()`, `@application_operation` and `impersonation_use` disappear.

### What must stay process-wide

A service instance now lives for one invocation, so state that used to persist on it moves to
infrastructure. Today that covers the `alru_cache` methods on `RestrictionService` and
`BuildTagService`, the permission rule cache, build lock coordination, background pools and
anything with `aclose`. An architecture test should reject `alru_cache` and similar state on
application services.

Building an application costs a few object allocations per invocation, and only for the
services it touches.

## Migration

Every step leaves the tree passing.

1. **Unit of work.** `SessionUnitOfWork` takes `context: ActingContext | None`. When it is
   `None`, it falls back to the ambient context, which the decorator still binds.
2. **Split the composition root.** Introduce `Infrastructure` and the per-process application
   classes. At first they expose the existing singletons, so edges can switch to
   `runtime.open(context)` while behaviour stays the same.
3. **Migrate services from the leaves up:** versions, tags, restrictions and permissions first,
   then builds, submissions and the rest. Each migrated service takes its actor, if it needs one,
   and a bound unit-of-work factory in its constructor, loses its method `context` parameters and its
   decorators, and is built by the application. An unmigrated singleton that depends on a
   migrated service receives `Callable[[ActingContext], Service]` until it migrates itself.
4. **Edges.** Replace `services.x.method(..., context=c)` with `app.x.method(...)`, and every
   `ActingContext.worker(...)` or `for_actor(...)` passed inline with `acting_as`.
5. **Remove the ambient path.** Delete the decorator, the `scope()` blocks, `current()` and
   `impersonation_use`. Make the unit-of-work context required. Replace
   `test_process_application_operations_require_context` with tests that core never reads
   `current_acting_context` and that application services hold no process state.

Tests build services directly with an actor and in-memory unit-of-work factories, or build an
application over fake infrastructure.

## Open questions

- Naming: `Application` or `Invocation`, and the per-process classes (`ApiApplication`, ...).
