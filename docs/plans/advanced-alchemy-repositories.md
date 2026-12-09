# Repository and service design

Design proposal, audited against commit `921f39517`. The audit inventoried the concrete
unit of work, scanned tracked Python sources for repository and service definitions, and
traced representative calls from the API, bot and worker through application code to SQL.
The counts below describe source structure. They do not measure traffic or database latency.

## The design to use

Give each application service a workflow its callers recognize. Give it a typed view of the
database operations that workflow needs. Several adapters can participate in one transaction,
and several workflows can share an adapter. Use direct SQLAlchemy by default. Use a private
Advanced Alchemy model repository when several ordinary operations benefit from the same
loading or querying configuration. Keep the public interface small enough that every method
has a caller and a defined result.

| When adding a method | Where it belongs |
|---|---|
| A rule computable from values already loaded | The entity or domain policy. For example, a build knows who maintains it. |
| An actor asks to change something | The application service authorizes the operation, obtains locks through its ports, coordinates writes and events, and commits the unit of work. Editor operations that need revision checks and replay use the existing edit executor. |
| A caller needs to display, search or export data | An application query specifies visibility and result shape. Its adapter selects the needed columns, applies predicates in SQL, and owns ordering, pagination and loading. A small feature can keep its reads and writes together. |
| A workflow needs to load or persist an entity | Its repository exposes the operation's real semantics. A tracked entity can change in place. Add an explicit save when it coordinates other persistence work, as build saving does. |
| A worker claims, completes or retries work | A queue adapter owns the database predicates and claim token. Commit the claim, do external work, and verify ownership in the completion transaction. Reuse `ClaimedRowQueue` where the queue's claim and acknowledgement rules fit. |
| Two features repeat the same database mechanics | Share the SQL implementation once their contracts match. Existing examples include keyset paging, revision flushing and queue claims. Keep feature-specific return types at the call site. |

The composition root already implements most of this design. `Services` binds services to
an invocation and its effective actor. A workflow declares a unit-of-work protocol listing
the adapters it needs. Each of the 59 cached adapter properties on `SqlAlchemyUnitOfWork`
binds to the same guarded session accessor. A helper that participates in a caller's write
receives that active unit of work. Uncommitted exit rolls back and commit ends repository
access. These rules also apply when an adapter calls Advanced Alchemy.
[Service composition](../../squid/bootstrap/__init__.py) ·
[Transaction composition](../../squid/bootstrap/unit_of_work.py) ·
[Entity and transaction conventions](../models.md)

**Advanced Alchemy.** The lockfile selects 1.12.0. Voting's private
`_VoteSessionModelRepository` uses the active session and the same relationship loads for
lookup by ID and listing open sessions. Voting still owns the snapshot returned to callers.
Settings and versions now use SQLAlchemy directly. A single `session.get` or `session.add`
is already a complete implementation for many ordinary methods. Where a model helper earns
its place, check the mapped primary key, flush/refresh and exception behavior, and keep commit
with the application. Explicit SQL remains appropriate for conditional writes, aggregate
projections and lock ordering. A service base that forwards CRUD would expose operations
without deciding who may perform them.
[Voting adapter](../../squid/core/voting/infrastructure/repository.py) ·
[Advanced Alchemy repository guide](https://advanced-alchemy.litestar.dev/latest/usage/repositories/basics.html)

## Naming repositories, services and their callers

Use these conventions for Python application and persistence code. Read a proposed name at
its call site. In `await uow.builds.get(build_id)`, the receiver supplies the subject, the
verb tells the reader a lookup can miss, and the argument identifies the key. Keep a qualifier
when it changes what a caller can see or what happens in the transaction.

### Classes and attributes

| Role | Convention | Current name → proposed name or retained example |
|---|---|---|
| Application workflow | `<Subject>Service`. Use the workflow as the subject when the aggregate supports several workflows. | Move compatibility operations from `BuildService` to `BuildCompatibilityService`. Keep `BuildService` for aggregate operations. |
| Application read service | `<Subject>QueryService` when callers need authorized or composed reads. | Keep `BuildQueryService` and `services.build_queries`. |
| Full repository interface and adapter | Application protocol `<Subject>Repository`, concrete PostgreSQL implementation `Postgres<Subject>Repository`. | Keep the `AccountRepository` protocol. Rename the infrastructure class of the same name to `PostgresAccountRepository`. Diagnostics already follows this convention. |
| Projection queries and queues | Use `<Subject>Queries` for a dedicated projection port and `<Subject>Queue` for a claim/acknowledgement port. Prefix concrete adapters with `Postgres`. | Projection portion of `BuildQueryRepository` → `BuildQueries` / `PostgresBuildQueries`. `RecordQueueRepository` → `RecordQueue`, matching `PostgresRecordQueue`. |
| Narrow consumer protocol | Name the capability the consumer uses. A protocol used solely to read vote outcomes can be a `VoteOutcomeReader`. | Keep the worker's `VoteOutcomeReader` and `BuildStatusWriter`. They deliberately expose only part of a service. |
| Composition properties | Use the plural entity or named capability. The receiver already identifies a service container or unit of work. | `services.version_service` → `services.versions`; `services.embedding_service` → `services.build_embeddings`. Keep `uow.versions` and `uow.build_locks`. |
| Conditional dependencies | Name the condition when two accessors expose the same type with different availability. | `Services.media_job_service` → `media_jobs` for always-available metadata access. Current optional `Services.media_jobs` → `enabled_media_jobs`. Migrate both sets of callers together. |

Use `<Workflow>UnitOfWork` for the protocol that groups capabilities needed in one transaction.
Test doubles can name the role they implement, such as `FakeAccountRepository`. An internal
Advanced Alchemy subclass can keep a private model-specific name like
`_VoteSessionModelRepository`. Only the adapter needs to know it exists.

### Methods

| Operation and contract | Preferred spelling | Current name → proposed name or retained example |
|---|---|---|
| Look up one entity by its primary key, returning `None` on a miss | `get` | `uow.builds.get_by_id(build_id)` → `uow.builds.get(build_id)`. |
| Use an alternate key, require a result, or take a lock | `get_by_<key>`, `require`, `get_for_update` respectively. A required lookup raises the domain missing-entity error. | Keep `get_by_identity(provider, subject)` and `builds.get_for_update(build_id)`. |
| Search by criteria and select one match | `find_<selection>` when several rows may match | Error reports' `find(reference, ...)` → `find_latest_matching(reference, ...)`. The newest unexpired match wins. |
| Load IDs in bulk | `get_many` for an ordered sequence of found entities, `map_by_id` for an ID-keyed mapping | Keep build `get_many(build_ids)`, which repeats duplicate IDs. Account repository `get_many(account_ids)` → `map_by_id(account_ids)`. |
| List or page matches and count them | `list_<subject>` for a sequence, `page_<subject>` for a `Page`, `count_<subject>` for a total | Error reports' `list_recent` → `page_recent`. Keep `count_recent`. Vote repository `get_role_weights` → `list_role_weights`. |
| Stage an entity or create one from inputs | `add(entity)` to stage one supplied by the caller, `create(...)` to construct and persist one | Error report repository `save(report)` → `add(report)`. API-key repository `add(key_id=..., ...)` → `create(...)`. Keep build `save(build)`, which coordinates aggregate persistence. |
| Perform a business transition or conditional write | Use the domain verb and its object where needed | Keep `cast_vote`, `consume_merge_ticket` and `touch_last_used`. On the proposed compatibility service, `report_compatibility` → `report` and `settle_version_results` → `settle_reports`. |

A bulk lookup that preserves missing positions has a different contract. The build adapter's
`get_builds_by_id` returns one slot per input ID, including `None`. Its only direct caller
found in tracked Python is a query-count test. If a feature needs that behavior, use
`get_many_aligned` and document the missing slots. Otherwise retire it when splitting the adapter.
At service boundaries retain qualifiers such as `public` where visibility changes the result.

### Parameters and local variables

| What the variable holds | Use | Current name → proposed name or retained example |
|---|---|---|
| A transaction factory, active transaction, or SQL session | `uow_factory`, `uow`, `session` | Keep `async with self._uow_factory() as uow`. In SQL adapters rename the callable `self._session` to `self._active_session` so `session = self._active_session()` reads correctly. This accessor returns the existing transaction's session. |
| One entity or several entities | The domain noun, singular or plural | In API-key creation, `model` → `api_key`. In account loading, `models` → `accounts`. Use `row` or `rows` for actual SQL result rows. |
| A collection, mapping, or page | Plural noun for a sequence, `<values>_by_<key>` for a mapping, `<subject>_page` for a page | In the version review queue, `results` → `pending_results_page`, `builds` → `summaries_by_build_id`, and iteration variable `r` → `pending_result`. |
| A key or authority | Qualify by domain role and identifier | Keep `build_id`, `reviewer_id`, `actor` and `public_account_id`. Use `account_id` for the internal key when both account identifiers are in scope. |
| A SQL expression or executed result | `statement` for a query being built, a domain noun for the loaded value | In build lookup, `stmt` → `statement` and `sql_build` → `build`. Use `result` while consuming a SQLAlchemy result object. |

For a rename, follow the symbol through its protocol, adapter, unit-of-work property, bootstrap,
callers, fixtures and test doubles. Python-local names can change independently of HTTP fields,
command names, stored keys and database columns. Changes to those contracts are a separate
product decision. The [shared package vocabulary](../squid-vocabulary.md) covers the standalone
libraries.

## Findings across the codebase

Counts refer to public methods and properties declared directly on the concrete class.
A reason to split is two groups of callers needing different responsibilities. Method
count alone is a poor guide, as the permissions and builds examples illustrate.

| Area | Finding and disposition |
|---|---|
| Builds | `BuildRepository` has 33 public members spanning aggregate writes, catalogue projections and compatibility reporting. Application code already distinguishes `BuildQueryService` from `BuildService`, yet both use `uow.builds`. Extract compatibility first, then give catalogue projections their own adapter. |
| Accounts | `AccountRepository` has 52 public members and `AccountService` has 37. Public creator projections, credit claims, identity verification and account merges have distinct callers. Start with creator-profile reads or the claim review workflow. Preserve atomic ticket consumption, credit rewrites and build history when working on merges. |
| Voting, guild settings | `VoteRepository` has 27 public members. Guild settings editors use its emoji presets and role weights, vote casting reads guild membership, and vote lifecycle methods change sessions. Extract configuration with its lock into a focused adapter shared by settings and voting. Keep membership and vote reads in the same scope when casting. |
| Notifications, starboard | Subscription edits, inbox reads, event materialization and delivery claims share one notification adapter. Delivery is a natural worker-facing split. Starboard configuration edits and reaction recounting also have separate callers. Preserve notification recipient projection in the claim statement and starboard recount semantics. |
| Permissions, edits, settings, tags, versions | Permission checks and administration already have separate services. Administration has 37 public members but grant, include and assignment changes depend on common authority and graph revision rules. Keep those rules together. Reuse the edit executor for reversible settings and definition changes. Keep version ordering and tag moderation decisions explicit. |
| Records, door ranges, catalogue, collections, suggestions, search, reports | Record queries, candidates, diagnostics, publication and queues already have separate adapters. Use these as examples for catalogue reads. Keep suggestions and search as typed queries, including stable page totals. Collections combine locked edits with visible item resolution. A collection reader can consume build summaries through a narrow read port. Catalogue statistics, exports and reports may compose several readers. |
| Submissions, schematics, media, artifacts | Drafts, finalization attempts, recalculation, intake, inference and rendering already have distinct owners. Finalization must validate the current claim and commit the resulting build with the draft transition. Media jobs mix serving content, staging, cleanup and processing. Separate content reads first if those callers grow. Binary artifact storage has its own lifecycle outside the SQL transaction. |
| Auth, CLI authorization, Minecraft authorization, idempotency | Keep the exact consume, reserve, expiry and guarded update statements. For example, OAuth state consumption chooses the winner in the database, and API-key use is updated subject to a throttling predicate. Generic read-then-update would change concurrency behavior. |
| Events, sync, work activity | Keep transactional event publication, claimed delivery/reconciliation, and activity queries as distinct capabilities. Worker queue health and database listeners have process-owned connections. These are valid lifetimes alongside application transactions. |
| Messages, posts, reactions, community | Preserve the first observation/deletion of a message and the revision guards on a post. Recording a sent post and its message belongs in one transaction. Reaction policies and community relay behavior can remain application or domain services without manufacturing a model repository. |
| Diagnostics, favourites | Keep small focused adapters. Diagnostics resolves a short reference to the newest eligible report and also computes daily counts. Generic single-row lookup and generic list pagination would obscure those contracts. |
| Clients, shared libraries and tooling | The API and Discord handlers share core workflows. The vote-outcome worker already consumes narrow reader/writer protocols. Web, CLI and Minecraft integrations consume transport contracts. The standalone `squid-storage` PostgreSQL session store owns lease-checked saves and admission reservations, a separate persistence contract. Migrations, maintenance scripts and export snapshots have explicit database lifetimes. |

## First implementation slices

1. **Build compatibility.** Introduce `Services.build_compatibility` for reporting, viewing and
   settling version results. Give its unit of work access to build lookup/locking, permissions,
   and a new `version_reports` adapter. Move the report SQL, pending tallies and settlement into
   that adapter. Both build saving and report settlement refresh compatibility and validate tag
   editions. Give that operation one implementation callable with their active session. Preserve
   advisory-lock order, one pending result per reporter/build/release, and reporter IDs returned
   on settlement. Switch the HTTP endpoints, Discord feedback and submission commands, and the
   shared review queue together. Keep the public HTTP and Discord interactions stable.
   [Service](../../squid/core/builds/application/services.py) ·
   [SQL](../../squid/core/builds/infrastructure/repository.py) ·
   [Review queue](../../squid/core/review_queues.py)
2. **Build catalogue reads.** Bind the projection methods of the existing
   `BuildQueryRepository` to a `build_queries` adapter. The protocol also includes full entity
   loading. Let full-detail callers share the aggregate loader and move summary/list/count/filter
   SQL together. Migrate record preview, notifications, collections and catalogue statistics
   according to the shape each consumes. Check approved-only visibility, requested ID order,
   empty pages, detached results and query counts against the current implementation.
   [Query contract](../../squid/core/builds/application/queries.py) ·
   [Query-count tests](../../tests/integration/builds/test_build_query_counts.py)
3. **Choose the next feature by demand.** Vote configuration is a bounded extraction with
   an existing settings consumer. Account creator reads are a larger extraction with a public
   visibility contract. Either can proceed independently. For each, follow the feature from
   caller through service, unit-of-work protocol and adapter, migrate its test doubles, and
   remove the old entry points in the same slice.

Validate moved policy with service tests and persistence behavior against PostgreSQL. For the
first slice use the existing build service, round-trip, submission target and bot feedback
tests. Exercise rollback of report writes and compatibility refresh together. For catalogue
reads use the pagination and query-count tests. The existing architecture tests cover transaction
ownership and dependency direction. A change to class structure alone gives no basis for a
performance claim.
[Transaction tests](../../tests/architecture/test_transactions.py) ·
[Dependency boundaries](../../tests/architecture/test_boundaries.py)
