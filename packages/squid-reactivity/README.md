# squid-reactivity

Reactive models with cached computed values, asynchronous values, and transactions.

You declare fields on a model. The package records which fields were read and notifies the
reader when one of them changes. A transaction groups related writes so that all of them
publish or none do.

Access reactive state on one owning thread, normally the event-loop thread. Background
workers must send their results back to that thread before reading or changing reactive state.
Independent threads can each own separate models, buses, subscriptions, and async executions,
including on free-threaded Python. Start each worker with a fresh context so it does not inherit
a caller's transaction, dependency collection, or diagnostic observers:

```python
from contextvars import Context
from threading import Thread

worker = Thread(target=run_worker, context=Context())
worker.start()
worker.join()
```

Here `run_worker` creates and uses its own reactive objects; it can run its own event loop.
Live reactive objects must not cross threads. Copied transactions are rejected, but the package
does not check thread ownership on every object access.

There are no dependencies. The API is alpha and may change before 1.0.

## Models

```python
from squid_reactivity import Reactive, computed, observe_reads, state, transaction


class Counter(Reactive):
    count: int = state(0)

    @computed
    def doubled(self) -> int:
        return self.count * 2


counter = Counter()
with transaction("Increment counter"):
    counter.count += 1

with observe_reads() as dependencies:
    assert counter.doubled == 2
```

`state()` declares a field. `@computed` declares a derived value,
which is cached until a reactive value it depends on changes. A `@computed` can depend on
another `@computed`. Reactivity is fine-grained: changing a field affects only what read
that field. Otherwise, a `Reactive` model is a plain object.

Synchronous computed values cache the first evaluation in each transaction and read policy.
Subsequent reads in that view use the cached result while its dependencies are current.
Closing a transaction discards its caches. Reads outside transactions use the committed cache.

## Transactions

A bare assignment takes effect immediately. Inside `with transaction(...)`, the block sees
its own writes but nothing is published until it exits. If it raises, the writes are
discarded. A nested block is part of the outer transaction, not a savepoint.

A transaction can stay open across an `await`, and another task may write while it waits.
The transaction could then publish a value it calculated from outdated data:

```python
with transaction("Increment counter"):
    seen = counter.count
    await save(seen)  # Meanwhile, another task sets counter.count = 5.
    counter.count = seen + 1  # Would replace that 5 with 1.
```

This block raises `ReactiveConflictError` when it exits and publishes nothing. It read
`count` and wrote `count`, and `count` changed in between. That is the check: every field
the transaction both read and wrote must be unchanged at commit.

A field the transaction only read is not checked. If the block had read `counter.limit` to
decide what to write to `count`, a change to `limit` would go unnoticed. Two blocks in
`squid_reactivity.transactions` control which reads are checked.

- `with strong_read():` also checks a field you read but do not write, such as `limit`.
- `with relaxed_read():` skips the check for a field you read and write.

A field you write without reading is never checked: the last commit wins.

## Reacting to changes

```python
from squid_reactivity import effect

logging = effect(lambda: print("count is", counter.count))  # Prints "count is 1".
counter.count = 5  # Prints "count is 5".
logging.close()
```

`effect(run)` runs the function now and again whenever a field it read has a new value. A
transaction that writes several of those fields causes one run, after it commits; one that
rolls back causes none. If `run` returns a function, that is its cleanup: it is called before
the next run and when the effect is closed.

An effect may assign fields, for example to keep one model in step with another. If it
assigns a field it also reads, it runs again until a run changes nothing.

`on_change(read, callback)` separates the two halves. Use it when you care about one value
and want to be told only when that value differs:

```python
from squid_reactivity import on_change

listener = on_change(lambda: counter.doubled, print)
counter.count = 6  # Prints 12.
listener.close()
```

`read` is read-only and decides what is watched. `callback` receives the new result, is not
called for the starting value, and cannot assign a field directly: to write, it opens its own
`transaction(...)`.

Both follow the same rules:

- Models hold them weakly. Keep the returned object for as long as it should run, and close
  it when you are done.
- They run after the commit has told its other subscribers and run its `after_commit`
  callbacks, never while the code that made the change still has a transaction open.
- They run one at a time, in the order they were notified. When one of them changes state,
  whatever that affects waits behind those already queued, so each hears about a change
  before it hears about what the change led to.
- One that reruns 100 times for a single change is treated as a loop. An error naming its
  function is logged and its remaining runs for that change are skipped. It stays
  subscribed and runs again after the next change. The change that triggered it is not
  affected.

### Doing it yourself

`effect` and `on_change` rerun as soon as the commit has been announced. A consumer that
needs to choose when to recompute, such as a renderer that delivers its result later, uses the parts underneath.

`observe_reads()`, used above, yields a `Dependencies` object and adds to it every field the
block reads, directly or through computed values. Use it after the block has finished. It
answers two questions:

- `dependencies.addresses() -> tuple[Any, ...]`: which fields should I listen to?
- `dependencies.current() -> bool`: is what I computed still correct?

A notification says that a field you read was written, not that your result is wrong. If
the block read a computed `parity := count % 2`, changing `count` from 1 to 3 notifies you,
but `parity` is the same and `current()` is still true. Check `current()` when you are
notified, and skip the recomputation if nothing you read has a new value.

To listen, give the resolved addresses (`Topic` or `CellAddress`) to `Subscriptions`:

```python
from squid_reactivity.subscriptions import Subscriptions

subscriptions = Subscriptions(lambda address: print("changed:", address))
subscriptions.stage(dependencies.addresses())
subscriptions.commit()
...
subscriptions.close()
```

`stage` subscribes to a new set of addresses while keeping the old set, and `commit` drops
the old set, so no notification is missed while you recompute. Models hold subscribers
weakly, so keep the subscriptions for as long as you want callbacks.

The block under `observe_reads()` is read-only, as are computed functions: assigning to
existing state raises `ReactiveWriteError`, though an object created there may still set up
its own fields. `capture_reads()` records without that restriction, and `untracked()` hides
reads from the recording.

To save and restore state across restarts, declare the fields to keep with
`state(persist=True)`. `export_state(model)` returns those fields as a dictionary, and
`restore_state(model, values)` assigns them back in one transaction. Other fields are
runtime-only: they are not exported, and restoring one is an error.

## Debugging reactive state

Use `inspect_model(model)` for the current state and `record()` for what happened over time.

```python
from squid_reactivity.diagnostics import inspect_model, record

before = counter.doubled
with record() as log:
    with transaction("Increment counter"):
        counter.count += 1
    assert counter.doubled == before + 2

snapshot = inspect_model(counter)
assert snapshot.inputs("doubled") == ("count",)
assert snapshot.checks(log.results[0])["count"].origin == "read_write"
for event in log.events:
    print(event)
```

The recording shows the commit, the change to `count` that invalidated `doubled`, and the
new computation. If a computation returns an equal result, downstream caches can stay
valid. Listener decisions show whether a callback needed to run.

### Reading a snapshot

`snapshot.cells` describes storage and versions. `snapshot.computed` describes the caches
visible in the current transaction and read policy. Inspection never evaluates a computed.
`inputs(name)` lists direct inputs in read order and marks dependencies outside the model
as `<external>`. To resolve those across a tree, combine each snapshot's `names` by identity.
Snapshots retain no field values or models.

### Reading a recording

`log.events` keeps the last 100 events by default, including operation and resource
transitions. `log.results` selects the transaction outcomes still in that window. Nested recordings
share these events. Only the innermost records computations and listener decisions.

For a click that starts a fetch which then publishes a result, the result's `cause` is
the fetch and its `root_transaction_id` identifies the click. `current_origin()` gives
the pair that new transactions and resource generations inherit. Operations start
independently unless you pass `start(caused_by=tx.context)` or another origin.

For a conflict, compare the expected and actual versions in `result.validation.preconditions`.
`snapshot.checks(result)` selects this model's checks by field name. Explicit checks take
precedence over strong reads, then ordinary reads of written cells. Validation is absent
if the body failed before validation or you passed `include_validation=False`.

For long-running monitoring, `observe_events(sink)` delivers outcomes and asynchronous
events without tracing computations. Supply an `EventLedger` or implement `accept(event)`.
Version checks are opt-in here. Both APIs omit metadata and hide exception messages by
default. Use `RedactionPolicy` to change those defaults.

### Responding to an outcome

If you opened the transaction, `tx.result` holds the live commit or rollback once the
outermost block exits. Use `after_commit`, `after_rollback`, or `after_result` to run a
callback then. To write from a callback, open a new transaction. It inherits the callback’s origin.
A `TransactionRelation` can link an undo, redo or compensation to the original transaction.

## Asynchronous values

```python
from squid_reactivity.resources import resource


class BuildPage(Reactive):
    build_id: int = state(42)

    @resource
    async def title(self) -> str:
        return await fetch_title(self.build_id)
```

`page.title.status` is `Pending`, `Ready`, or `Failed`. Reading it never starts I/O;
`await page.title` runs the loader in your task. Changing `build_id` makes the resource
pending again.

Callers in the same transaction share a load, as do callers outside transactions.
If its inputs change while it runs, the result is discarded. If the resource is still
pending, `await page.title.resolve()` returns `Pending` and `await page.title` raises
`ResourceNotReadyError`. Await it again to retry.
Keep loaders free of side effects. To cancel superseded work as soon as invalidation
is detected, load inside `abandon_superseded_loads(anyio.CancelScope)`.

### Resources in transactions

A transaction can reuse a current value. It runs new loads privately against its own
inputs. `replace(value)`, `invalidate()`, and `await reload()` all change that same
view. A replacement stays authoritative through commit, even if you update its inputs
later in the block. Subsequent input changes can make it pending again.

Commit publishes the fields and resources together before notifying subscribers.
An implicit load loses to a newer committed resource. Explicit writes follow the
field conflict rules, and a strong read checks both the resource and its tracked
field inputs. Rollback discards private results. Read-only transactions may load
privately but cannot replace, invalidate, or reload a resource.

### What readers see while loading

- `@resource` reports `Pending`, and the reader decides what to show.
- `@resource(pending=PendingMode.ATOMIC)` reports `Pending` only before its first load, by
  raising `AtomicResourcePending`. While it reloads, readers get the previous value, so a
  message can keep showing old content until the new content is ready.
- `@computed` on an `async def` reads as the value itself and raises the loader's error if
  it failed. While it or anything it reads is reloading, reading it raises
  `AtomicResourcePending`, so a renderer waits for the whole chain and never shows a new
  input beside an old result. Its loader runs read-only.

For work with side effects, declare an `@operation` from `squid_reactivity.operations`. Each
`start()` creates a separate execution with its own progress, outcome, and causal ID.

## Things outside your models

A topic stands for something reactive code depends on but cannot read as a field, such as a
database row:

```python
from squid_reactivity.topics import LocalTopicBus

bus = LocalTopicBus()
build_changes = bus.topic("build", "42")
build_changes.watch()  # Read inside a computed function, resource loader, or observe_reads() block.
build_changes.publish()  # Notify after a database change or incoming bridge message.
```

`watch()` records the dependency; fetching the handle does not. Handles appear in
`dependencies.addresses()` and go to `Subscriptions` like fields do. The same
name on two buses is two topics. A bridge that only has the name can call
`bus.publish(TopicName("build", "42"))` to the same effect.

`LocalTopicBus` calls subscribers synchronously, in subscription order. If one raises, the
rest still run and the error goes to `on_subscriber_error`, which logs by default. For
queues or network delivery, implement the `TopicBus` protocol.

## Modules

Import from the modules below. A module or name that starts with an underscore is private
and can change in any release.

- `squid_reactivity` has what models and their readers need: fields, computed values,
  transactions, read tracking, effects, and common errors.
- `squid_reactivity.transactions` adds read policies, participants, results, patches, and errors.
  Participants can inherit `VersionSource` to track reads of externally stored state.
- `squid_reactivity.subscriptions` manages subscriptions and listener lifetimes.
- `squid_reactivity.diagnostics` has model inspection, recordings, event sinks and redaction.
- `squid_reactivity.resources` and `squid_reactivity.operations` have asynchronous values and
  explicitly started work.
- `squid_reactivity.topics` has buses, codecs, and the address types.
- `squid_reactivity.completion` has `Completion`, an asynchronous result several tasks can await.

To explore the implementation, [follow an effect as its inputs change](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-reactivity/src/squid_reactivity/__init__.py)
or [trace a transaction from staging through publication](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-reactivity/src/squid_reactivity/transactions/__init__.py).
