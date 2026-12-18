# Rejection reasons

A rejected submitter should learn why and what to change, whichever surface made the
decision. Staff should give a common reason in one pick and add a note only when it helps.

## Today

`build_submissions.feedback` holds an optional free-text note, but only some paths fill it:

| Path | Reason |
| --- | --- |
| Web staff decision ([SubmissionVote.svelte](../../web/src/features/submissions/SubmissionVote.svelte)) | Optional note |
| Discord take-down ([report_inbox.py](../../squid/bot/catalogue/report_inbox.py)) | Optional note |
| Discord **Reject** on a build card ([build_review.py](../../squid/bot/catalogue/build_review.py)) | None, a confirm prompt only |
| Duplicate merge (`BuildModeration`) | None |
| Community vote denial ([worker/events.py](../../squid/worker/events.py)) | None |

Only the web submission page shows the note. The DM and inbox say "Build #N was rejected."
A merged duplicate also fires `build.denied`, so its maintainers hear "rejected" for a build
whose credits moved to the kept one.

## Reasons

Core defines a fixed `RejectionReason` list. Each reason has a localized title and a sentence
telling the submitter what to do:

- `missing_evidence`: no source, link or schematic
- `media`: attachments could not be read
- `conflicting_measurements`
- `rules`: outside the [door rules](../door-rules.md)
- `duplicate`: set only by a merge, with the kept build
- `community_vote`: set only by a vote outcome
- `other`: needs a note

Add `rejection_reason` and `merged_into_build_id` to `build_submissions`. The existing
`feedback` column stays as the staff note. Because only the code is stored, each reader sees
the reason in their own language. The note stays as written. `BUILD_STATUS_EDIT` accepts a
reason only with `REJECTED`, as it does `feedback`. A status edit that drops the reason clears
it, so undoing a rejection leaves nothing stale behind.

Reasons live in code rather than in staff-editable snippets as in Modmail. They need
translations and line up with review flags and rules. Editable snippets would be free text in
one language. Revisit this if staff keep typing the same note.

## Surfaces

1. **Discord Reject** opens a form like take-down: a reason choice plus an optional note.
   Submitting the form confirms the decision. Approve keeps its prompt. A card opened from a
   review queue preselects the reason that matches its flags: `no_evidence`,
   `mirror_failed`, or the conflict queue.
2. **Web decision form** adds a reason select above the note. Rejecting requires a reason,
   and `other` also requires a note.
3. **Take-down** offers the same choice, in Discord and on the web.
4. **Duplicate merge** records `duplicate` and the kept build. The notice reads "merged into
   #keep", with a link, instead of "rejected".
5. **Vote denial** records `community_vote`.
6. **Notifications**: the `BUILD_DENIED` payload snapshots the reason, the merge target and
   the note when the notice is created. The DM (`notification_details`), the inbox API
   (`BuildOutcomeNotification`) and the web inbox show them under the summary. Every
   maintainer sees the note, as take-down already promises. A DM shortens a long note and
   links to the full one on the submission page.

`SubmissionReviews.decide` takes the reason for edits too, beside `feedback`.

## Order

1. core: reason list, migration, edit validation, decision and take-down APIs, regenerated types
2. notifications: payload and DM and inbox rendering
3. bot: reject form and the take-down choice
4. web: decision and take-down selects, inbox rendering
5. merge and vote outcomes record their reasons

## Later: ask before rejecting

What Modmail really does well is let staff and users talk. In Squid that would be a
"changes requested" state. The build stays pending, the submitter gets a reason and a note,
and an edit sends the build back to the queue. Build it only if staff reject builds just to
ask for something. The reasons above would become its request text.
