# Web and API audit

The highest priority is preserving the facts people intended to save and review.
I compared the Astro loaders and Svelte components with the HTTP handlers and core
services. I ran the first two examples against local functions. The remaining
findings follow the code paths, without concurrent browser sessions or production
timings. Web paths below start at `web/src/`. The records code was changing during
the audit, so the records references use `c6bb0edb9`.

## Reproduced discrepancies

1. **Editing one opening axis can discard source facts.**
   In `features/submissions/expansion.ts`, give `withAxis` a parameter named `n`
   and a branch with `opening_width = "n"` and `claimed_record_domain = "n >= 5"`.
   Fix the width at 3. The web result keeps the claim but drops `n`. Python's
   `with_axis` in `squid/core/builds/domain/expandable_size.py` keeps both.
   The web code misses references in claims and prunes even previously unused
   parameters. Its cleanup also returns null for a branch containing only
   `opening_width = "2*n"` after fixing height at 3. Python retains the formula.
   Have draft changes accept an axis edit against a revision and apply it in core.
   Return the updated document and axis descriptions. Once the client sends a
   truncated replacement, validation cannot tell what the user meant to delete.

2. **An unchanged build can appear to have changed size.**
   When a new submission's reviewed revision is no longer available as a build
   page, `features/submissions/SubmissionReview.svelte` compares formatted rows.
   For a 9 × 7 × 4 build, `factRows` in `status.ts` produced one submitted key
   (`dimensions`) and three reviewed keys (`width`, `height`, `depth`). The
   comparison therefore shows one removal and three additions. The shapes come
   from `BuildSubmission.visible_content` in `squid/core/submissions/models/reviews.py`
   and the snapshot projection in `squid/core/auth/infrastructure/viewer.py`.
   Project both revisions onto the same owner-visible fields and compute changes
   on typed values in core. Keep labels and units in the UI. Distinguish facts
   absent from the snapshot from facts explicitly removed.

## Writes that need a backend guarantee

3. **A stale tab can submit a newer draft it never showed.**
   `features/submissions/DraftEditor.svelte` flushes local edits before submitting.
   With nothing pending, `draft-sync.ts` makes no request. If another tab saved
   revision 8 while this one shows 7, `submit_draft` in `squid/api/v1/submissions.py`
   receives no expected revision. The check in
   `squid/core/submissions/application/finalization.py` compares two server reads,
   which can both see 8. Pass the acknowledged revision through finalization and
   check it when committing a new attempt or finishing an edit. Preserve replay
   of an already accepted request.

4. **Saving the collection form can undo another tab's work.**
   The fallback form in `features/catalogue/AddToCollection.svelte` posts checked
   IDs. `loadAddToCollection` in `server/collections.ts` re-reads every collection.
   If another tab just added this target to a new collection, the old form omits
   that ID and the handler removes the new entry. Each write commits separately,
   so a later failure can also leave a partial save. Send only changes from the
   rendered selection, with original entry IDs or revisions. Apply the batch in
   one transaction in `squid/core/collections/service.py`. The hydrated picker
   already sends individual user actions.

5. **Undoing removal can restore an entry in the wrong place.**
   The restore action in `server/collections.ts` appends, takes the last entry ID,
   then moves it with a second request. A revision conflict on the move leaves the
   append committed. Let `AddEntry` accept an optional `before_entry_id` and
   validate the position in the same collection edit.

## Reads that make the web client reconstruct backend decisions

6. **Review counts require loading every readable queue.**
   `server/review.ts` asks for the queue directory, fetches one item per readable
   queue, then loads the selected page. With seven tabs that's nine API calls
   before tab-specific extras. A failed probe blocks unrelated queues. Add
   permission-scoped pending totals to the directory in
   `squid/api/v1/review_queues.py`, using the same predicates as each queue.
   Leave tab order and selection in the UI.

7. **A restriction page downloads every official restriction to follow tier links.**
   `server/tags.ts` walks all pages and filters by family. `broaderTiers` in
   `features/catalogue/tags.ts` then traverses direct links. Core already walks
   those relationships in `squid/core/tags/domain/official.py:broader_keys`.
   Return ordered family members and implied tier IDs on restriction detail,
   respecting publication visibility. A family-aware search would also avoid
   fetching the entire rulebook alongside its matches.

8. **Record browsing reconstructs search availability and retries default queries.**
   `pages/records/[edition]/index.astro` infers indexed releases from aliases and
   strips searches for other releases. This duplicates the projection rule in
   `squid/core/search/infrastructure/projection.py`. Expose search availability
   per scope. The same page tries `smallest` and repeats the listing when only
   other criteria exist. Resolve an omitted criterion in the records query and
   return the effective choice. Preserve explicit filters even when empty.

9. **Two loaders guess which input failed validation.**
   The records page and `server/builds.ts` treat a 400 `INVALID_QUERY` without
   a character position as an opening error when an opening was supplied.
   They then retry without it. Identify `opening` explicitly in the error from
   `squid/core/builds/domain/opening_filter.py`. The UI can decide whether to
   keep showing results while the user corrects that field.

10. **Release ranges depend on parsing option text.**
    `features/submissions/CompatibilityField.svelte` strips edition prefixes,
    slices a newest-first list and checks for the English prefix `Beta `.
    `ReleaseClaim.select` in `squid/core/builds/domain/release_claims.py` uses
    release kind and catalogue order. Expose edition, release kind, claim value
    and order on version options from
    `squid/core/suggestions/infrastructure/providers/versions.py`. This keeps
    the picker responsive without making labels part of the validation rules.
