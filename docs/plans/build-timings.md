# Keep a build's timings on the build

## Problem

Fastest records read timings from two places. `door_timing_variants` and
`extender_timing_variants` hold labelled measurements per build; when a build has any, records
use them and ignore the timings on the build itself (`squid/core/records/infrastructure/candidates.py`).

Nothing in the application writes those tables. Their only rows come from the July migration
`a71c4e9d2f10`, which copied each door's opening and closing times into a `legacy` variant. So
for every door submitted before then:

- Editing its timings changes the build but not its fastest-record standing.
- Its reset times, added to the form in revision 14, never reach records.

Extender variants were never filled, so extender reset times (`RecordFact.RETRACTION_RESET`,
`EXTENSION_RESET`) have no source at all.

The variants also cost every reader: category changes lock them, history snapshots copy
them, and record previews of old revisions read them.

## Design

A build's timings are the ones on the build, which `BuildSpec`, the form, editing and history
already carry. The variant tables go. If a build ever needs several measured behaviours, they
should arrive as a field of the spec, so submission, editing and review carry them too.

## Phases

1. **Drop the variant tables.** A migration fills each door's empty timing columns from its
   variant (`default` before `legacy`), then drops both tables and their triggers. Values already
   on the build win, since they are the edited ones. The migration refuses if a variant has any
   other label, because someone measured it on purpose. Records build the one timing from the
   build; `change_category`, the history snapshot function and record previews stop reading
   variants. Old snapshots keep their variant keys, which previews ignore. Records recompute
   afterwards, and owners of affected doors may see their standing change.
2. **Extender reset times.** Either add `retraction_reset_time` and `extension_reset_time` to
   `Extender` and `ExtenderSpec`, ask for them in a new form revision and bind them as the door
   reset times are, or remove the two record facts. This is a product decision; the first
   matches doors.
3. **One timing per candidate.** `Candidate.timing_variants` and `reduce_timing_variants`
   exist to pick among variants. With one timing each, a candidate holds a `TimingVariant`
   (renamed `Timing`) directly, and `DoorEvidence` follows.

## Risks

- Phase 1 changes record holders where a door's edited timings differ from its legacy row. The
  migration should report how many builds that affects before it runs in production.
- Downgrade recreates empty tables. The dropped rows only duplicated or predated the builds'
  own timings, so nothing is lost that records should still use.
