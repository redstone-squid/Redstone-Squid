# Refactoring a Squid library

Trace a real call from the public API through the result and cleanup. For a
change shared by several targets, compare two of them. A Discord renderer and
an HTML renderer may repeat a planning decision even when they share a helper.

## Decide where the behavior belongs

- Move a calculation that needs one object's private state onto that object.
  Keep a stateless conversion as a function when it has no natural owner.
- Give shared policy one implementation. Keep platform limits and output in
  their adapters. The [import rules](../tests/architecture/test_boundaries.py)
  show which packages can depend on each other.
- Carry types through callbacks, storage and results. If a heterogeneous
  collection loses type information, restore it at the boundary and explain
  the invariant there.
- Check every caller before removing a helper. Look for registrations, patch
  targets, re-exports and examples. A named rule, a callback or a factory
  can earn its name even with one caller.

## Check the failure path

For a cache, list everything that can change the result. A hit may still need
to record reactive reads. For a background operation, identify who cancels it
and what cleanup still runs after a partial failure. For a write, find the
commit point and check what a retry can repeat.

Migrate callers and remove the old path in reviewable steps. If the public
surface changed, update the package examples and export checks. See
[framework checks](../.github/CONTRIBUTING.md#framework-changes).
