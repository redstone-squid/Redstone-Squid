# squid-storage

Memory, SQLite, and PostgreSQL stores for durable UI sessions and typed, scoped application
values. Session stores coordinate ownership across hosts. Scoped stores support expiry and
versioned codecs, and can persist reactive models through `PersistentStatePool`.

The API is in alpha. [Build the wheels](https://redstone-squid.github.io/Redstone-Squid/squid-ui/#install-from-source) first.

```console
python -m pip install --find-links dist squid-storage==0.1.0a1
python -m pip install --find-links dist 'squid-storage[postgres]==0.1.0a1'
```

```python
from squid_storage import JsonSlotCodec, MemoryScopedStore, Slot

store = MemoryScopedStore()
slot = Slot[str, dict[str, str]]("preferences", JsonSlotCodec(), version=1)

await store.put(slot, "user:42", {"theme": "dark"})
preferences = await store.get(slot, "user:42")
```

For application types, use `JsonSlotCodec(decoder=load, encoder=dump)`. The store calls
`load(data, stored_version)` for every read and `dump(value)` on writes. A read can
migrate older data without rewriting the row.

`SQLiteScopedStore` takes a file path. `PostgresScopedStore` takes an application-owned asyncpg pool.

Use one scope type per slot with the default SQL encoding. It accepts nonempty strings,
bytes, integers, booleans and finite floats except negative zero. For mixed or custom
types, use canonical strings or a stable `scope_encoder` that preserves Python
equality across all slots. For example, the default keys for `1` and `"int:1"` collide.

Slot names and encoded scopes must be nonempty UTF-8 text without NUL characters.
Keep both compact enough to fit together in a PostgreSQL index entry.
The encoder applies to every slot in the store. Use `scope_encoder=repr` only if
all existing keys used a stable `repr`. Migrate rows whose key format changes.

`await pool.retire(scope)` drains that model's writes and releases it from
`PersistentStatePool`. The stored value remains available for the next load.

Run the shared backend contracts with `uv run --locked pytest packages/squid-storage/tests`.
Add `--storage-postgres` to include PostgreSQL through Docker, or supply
`--storage-postgres-dsn` (or `SQUID_STORAGE_TEST_DSN`) for an existing database. Each PostgreSQL
test creates and removes an isolated schema; the test role needs permission to create schemas.

- [Suite overview](https://redstone-squid.github.io/Redstone-Squid/squid-ui/)
