# Bind services to one invocation

## Problem

Each process built its services once, so every method took `context: ActingContext` and
forwarded it. Persistence attribution and impersonation auditing read a context variable that
`@application_operation` and over a hundred `with context.scope()` blocks bound on every call.
Forgetting either type-checked and silently dropped attribution, and tests found upload handlers,
the bot error wrapper, reaction shards and screen loaders reaching services with the wrong
ambient context, or none.

## Design

An invocation has exactly one acting context, bound once when its services are built.

**`Infrastructure`** (`squid/bootstrap/__init__.py`) lives for the process: configuration, the
database engine, HTTP and Discord clients, the embedding model, the artifact store, the media
processor, schematic resources, the permission cache and epoch, and every cache, limiter or
tracker that must outlive a request (`TtlCache`, `CandidateCache`, `BuildLockTracker`,
`anyio.CapacityLimiter`s). It holds no identity.

**`Services`** is built from infrastructure and one `ActingContext` by `Infrastructure.open`, and
builds each service lazily. Each process wraps it in its own application exposing only that
process's capabilities: `ApiApplication`, `BotApplication` and `WorkerApplication`
(`squid/runtime.py`). `ApplicationRuntime.open(context)` returns one.

Only the parts that use identity receive it:

- The unit of work alone holds the full context. It binds work attribution and counts
  impersonated commits. The few services that need the operator, session or invocation ID, such
  as replay fingerprints and browser sessions, read `uow.context` (`AttributedUnitOfWork`).
- Services that authorize or act on the caller's behalf take `actor: Actor` in their constructor
  and read `self._actor`. Worker-only operations check `self._actor.require_worker()`.
- Services that do not care who calls take only their bound unit-of-work factory.
- Decisions about someone other than the caller, such as whether an actor may edit a build, take
  that actor as an argument.

Process state never lives on a service. A service that needs it receives it from
infrastructure.

## Edges

- The API's authentication middleware resolves the caller. The `application` dependency opens
  the application for the caller's context. Credential checks open an anonymous one.
- The bot's ingress (interactions, commands, routes, gateway events) binds the invocation's
  context in `current_acting_context`. `RedstoneSquid.current_application()` opens the
  application for it and `application_for(actor)` opens it for a verified, enriched actor.
  Cogs, screens and renderers outlive invocations, so they keep the bot and open an application
  when they act, never an application or one of its services.
- Each periodic run and queue delivery is its own worker invocation. `start_periodic` and
  `DomainEventRunner` pass the run's or attempt's context to their callbacks. Services that
  process batches open each item's services through an `attempts` callable, so every attempt
  acts as itself.

`current_acting_context` remains only for what is truly ambient. Edges and `worker_execution` set
it, and log capture and locale resolution read it. Core services never read it;
`tests/architecture/test_application_actors.py` enforces this and that no service takes an
`ActingContext`.
