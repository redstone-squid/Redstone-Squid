# Unit of work composition

Persistence used to define the unit of work that builds a repository for every feature package, so
`squid.core.persistence` imported every feature and the import graph could not show which packages
depend on which.

## Where things live

`squid/core/persistence/unit_of_work.py` keeps `SessionUnitOfWork` (session, transaction, attribution)
and `export_snapshot`, which takes a builder for the unit of work it hands to readers. The
composition root, `squid/bootstrap/`, holds `SqlAlchemyUnitOfWork` with its repositories, the
impersonation commit counter and the stale-revision translation. The submissions and schematics
assemblies live there too: they pass one factory to many services, and those services' protocols
cannot be merged into one because their bases conflict in method resolution order.
`test_persistence_imports_no_feature_package` keeps persistence from importing feature packages.

## Cross-package transactions

Services declare the unit-of-work protocol they use. `test_cross_package_transactions_are_listed`
finds every protocol that first combines repositories of several packages and compares the set with
`CROSS_PACKAGE_TRANSACTIONS`, which gives one reason per entry. Authorization, edit receipts, events,
idempotency and attribution are shared and not counted.

Writing to several packages in one transaction is normal for a single-database monolith. Keep an
entry unless it causes a problem, such as lock contention or a slow side effect inside the
transaction; then move that write to a queue or a domain event under `change-propagation.md`.
Writing the list removed two stale combinations: the tag protocols still exposed builds and
accounts after the apply-to-build path was removed.
