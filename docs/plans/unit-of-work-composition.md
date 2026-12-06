# Compose the unit of work outside persistence

## Problem

The unit of work that builds a repository for every feature package used to live in
`squid.core.persistence`, so persistence imported every feature and the import graph could not
show which packages depend on which.

Services never needed the concrete class. Each declares the protocol it uses, such as
`BuildFieldsUnitOfWork(BuildEditUnitOfWork, SettingsUnitOfWork)`. Protocols that combine several
packages' repositories also show where a service writes to another package's tables in the same
transaction, but nothing collects that view.

## Done: move the assembly

`squid/core/persistence/unit_of_work.py` keeps `SessionUnitOfWork` (session, transaction, attribution)
and `export_snapshot`, which takes a builder for the unit of work it hands to readers. The
composition root, `squid/bootstrap/`, holds `SqlAlchemyUnitOfWork` with its repositories, the
impersonation commit counter and the stale-revision translation. The submissions and schematics
assemblies moved there too: they pass one factory to many services, and their protocols cannot be
merged into one because the bases conflict in method resolution order.
`test_persistence_imports_no_feature_package` keeps persistence from importing feature packages
again.

## Next: track cross-package transactions

Writing to several packages in one transaction is normal for a single-database monolith; keep it
unless it causes a problem, such as lock contention or a slow side effect inside the transaction.

1. Add an architecture test that walks every unit-of-work protocol's bases, works out which
   packages' repositories it combines, and compares that with an allowlist giving one reason per
   entry. A new cross-package transaction then shows up in review as a change to the allowlist.
2. When an entry does cause trouble, move that write to a queue or a domain event under
   `change-propagation.md`.
