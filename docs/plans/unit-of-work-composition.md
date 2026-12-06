# Compose the unit of work outside persistence

## Problem

`squid/core/persistence/unit_of_work.py` defines `SqlAlchemyUnitOfWork`, which builds about 55
repositories from every feature package. So `squid.core.persistence` imports all of them, and the
import graph cannot show which packages depend on which.

Services do not use the concrete class. Each declares the protocol it needs, such as
`BuildFieldsUnitOfWork(BuildEditUnitOfWork, SettingsUnitOfWork)`, and only the bootstraps
(`squid/bootstrap.py`, and the schematics and submissions bootstraps) name
`SqlAlchemyUnitOfWork`. Those narrow protocols also show where a service writes to another
package's tables in the same transaction, but nothing collects that view.

## Design

Persistence keeps what every package shares: the session, the transaction lifecycle, retries and
impersonation. The class that assembles every repository moves to the composition root, which
already depends on every package.

## Phases

1. **Move the assembly.** Split `SqlAlchemyUnitOfWork` into a base class in persistence (session
   and transaction) and the concrete class with its repository properties in `squid/bootstrap.py`
   or a module beside it. Move `export_snapshot` with it. Add a boundary test that
   `squid.core.persistence` imports no feature package other than its own models registry.
2. **List cross-package writes.** For each unit-of-work protocol that combines repositories from
   several packages, record which writes must share one transaction. Keep those. Move the others
   to a queue or a domain event (see `change-propagation.md`).

Per-package repository registries were considered too. They would hide the same dependencies
behind lookups, and the typed protocols already give services narrow views, so this plan doesn't
add them.
