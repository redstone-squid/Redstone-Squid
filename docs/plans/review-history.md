# Current work and review history

## Members

[Profile settings](../../web/src/pages/settings/profile.astro) shows current
credited names and pending claims. Credit ownership comes from attribution.
Reassigning a credit leaves the original claim decision intact.

[My builds](../../web/src/pages/me/builds.astro) puts requests for changes first.
Drafts, including shared drafts, and the published portfolio page independently.
The account menu, My builds and Discord link to [My requests](../../web/src/pages/me/requests.astro).

- `/me/requests` shows completed submissions and edits. The owner can open the
  submission even when there is no public build.
- `/me/requests?tab=claims` shows completed credit claims, including each build
  granted or declined. Claim notifications link to one decision with `&claim=<id>`.
- `view=active` switches either list to work in progress. Both views are private.
  The API filters by owner and status before counting and paging.

## Reviewers

[Review](../../web/src/server/review.ts) opens the first readable queue with work.
Badges count only current work. A reviewer can open `/review?tab=<queue>&view=history`
even when the badge is zero. [Queue discovery](../../squid/core/review_queues.py)
returns a `history_path` for readers where available. Builds and corrections
use their workflow queries. The other views read [retained records](../../squid/core/persistence/review_history.py).

Discord's `/review` has the same four tabs. Edits, version disputes and build-log edits link to the website.

| Queue | Current work | Other views |
| --- | --- | --- |
| Submissions | Open builds and edits needing a decision, vote or reply, or whose passed edit was never applied | With author and Decided. A submission link with `review_session_id` shows a past round and its result separately from the current status. The review page shows messages, edits and decisions in one [timeline](case-conversations.md#versions). |
| Attention | Drafts needing help | Live only. Drafts can expire, be discarded or return to the inbox. |
| Cleanup: Files and Questions | Unsorted files by post, builds whose post and facts disagree, what the description cleanup asked, and doors without the sizes they support | Recent actions shows recorded catalogue issue edits and revision numbers. Ordinary edits can clear an issue too. Answers to the description cleanup are under Reports. |
| Cleanup: One-off tags | Unmatched tag names that only one build uses and nobody proposed | With the Tags history: each saved row is a tag decision. |
| Corrections | Unapplied, unexpired proposals | Applied and expired proposals with field comparisons. |
| Reports | Members' open reports grouped by subject and kind | Individual actioned or dismissed reports. A resolution ID connects reports handled together, including takedowns across kinds. |
| Versions | Pending results grouped by build and release | Settled results with their shared decision and settlement ID. |
| Tags | Unresolved names and pending proposals | Every decision on a name, proposal or community tag, with per-build results. Separate filters show proposals by current moderation status. |
| Claims | Pending claims | Approved and rejected claims with the original selection and granted subset. Linked identities stay in the pending review form. |

## Older records

Where a decision date is missing, the UI labels the filing date. Earlier report
batches and tag operation results cannot be reconstructed reliably. Rejections,
archives, merges, splits and measurement approvals were recorded only from
2026-12-25; the status filters still list the earlier ones. Older
version results appear only when a reviewer is recorded because some results
were confirmed immediately. New claim notifications follow delivery preferences.
Members can still read decisions after dismissing or opting out of notifications.
