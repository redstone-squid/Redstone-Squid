# Web and API audit

All ten findings have been addressed. The web client owns form interactions,
localized labels and navigation. Core owns the decisions described below.

## Submissions

- Changing an opening axis used to lose parameters referenced only by a record
  claim, and could discard a formula on another axis. A `door_expansion` set
  operation can carry the source document, `measured` opening and pending
  `axis_edits`. Core applies them with `with_axis` at the draft revision and
  returns the resulting document. The editor displays pending choices locally.
- An unchanged size once appeared as one removal and three additions. Core
  compares submitted and reviewed dimensions as named sides. New submissions
  use the same `changes` field as edits. Only comparable, owner-visible snapshot
  fields participate. A missing snapshot field does not imply removal.
- The web editor sends the acknowledged `base_revision` when submitting.
  A stale submission fails with 412. Retries can still read an accepted result.
  Callers omitting the revision submit the current draft.
- Approved version choices include the release's edition, kind, number and
  newest-first rank. A range ends on a release of the same kind at an equal
  or lower rank. Labels are for display.

## Collections

- The fallback picker sends only changes from the rendered membership and the
  original collection revisions. `POST /v1/collections/memberships` applies
  them and optional collection creation together. A stale revision rolls back
  the batch. The live picker still saves each individual toggle immediately.
- Undo sends `before_entry_id` when adding the entry. A missing anchor fails
  the insertion without leaving the item at the end.

## Catalogue and review

- The session exposes the readable queue totals it already calculates for the
  header. The review page requests just the selected listing and its form data.
- Restriction detail carries ordered published tiers and implied tier IDs.
  Tag search accepts `include_families` to keep matching families together.
- Record editions advertise searchable scopes. For an implicit series filter
  the web page takes `series_criterion` from the choices response before
  requesting records. An explicit criterion can return an empty listing.
- Invalid opening expressions identify `opening` in the validation issues.
  Build and record listings retry without that field only for this error.
