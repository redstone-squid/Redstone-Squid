# Current work and review history

Keep account pages focused on what someone owns and what needs their attention.
Give members a private **My requests** page and reviewers a **History** view within
each queue that has records to show. A decision can change the catalogue, close a
request and notify a member. Each of those answers a different question.

## Member experience

- **Profile settings.** Show current credited names and pending claims. Keep the
  link from [the credited name page](../../web/src/features/catalogue/CreditedName.svelte)
  working. Offer **View past claims** even when nothing is pending. An approved
  claim stays approved if someone later reassigns the credit. Current ownership
  comes from attribution.
- **My Builds.** Keep active drafts, submissions and the published portfolio.
  Put changes requested first, with a way back to the conversation and editor.
  [Web](../../web/src/pages/me/builds.astro) asks for 50 pending submissions and
  ten rejections, omitting changes requested. [Discord](../../squid/bot/accounts/builds.py)
  already includes changes requested. Move rejections to My requests. Give every
  truncated list a way to reach the rest, including shared drafts where the
  [ten-draft response](../../squid/api/v1/submissions.py) can hide active work.
- **My requests.** Start with separate paginated Submissions and Credit claims
  lists. Default to completed requests, with a filter for active ones. Include
  approved, rejected, cancelled and stale submissions, including edits. Link to
  the submission even if there is no public build. Show which credits were
  granted on partial approvals. Keep the page private and link it from Discord.
- **Notifications.** Add a claim outcome notification linking to the specific
  request before removing outcomes from the account screens. The existing
  [notification kinds](../../squid/core/notifications/domain.py) cover submission
  decisions but omit claims. People must still be able to find a decision after
  dismissing a notification or opting out.

## Reviewer experience

Keep [Review](../../web/src/server/review.ts) on current work by default. Preserve
its first nonempty queue selection and pending badges. Within a tab, allow a
bookmarkable History view even at zero pending. Reset pagination and filters when
switching views. Keep “I haven't voted” on open votes only. Show outcome, subject,
date, and reviewer or reason when recorded and visible. Link to the exact decision.
If the subject has since reopened, offer a separate link to current work.

| Queue | Current work | What history can show |
| --- | --- | --- |
| [Builds](../../squid/api/v1/votes.py) | Open build and edit votes | Query closed sessions and display the result, including cancellations. Link via `review_session_id` where a submission exists. A reopened submission can have several rounds. The [detail query](../../squid/core/auth/infrastructure/viewer.py) selects the reviewed revision but still returns today's submission status. Label these separately. |
| [Cases](../../squid/core/conversations/domain.py) | Staff owe a reply | Add Waiting on author and All conversations alongside the inbox. Use the existing timeline for decisions, resubmissions and reopenings. A staff reply can remove an item from the inbox while review continues. Determine completion from the submission. |
| [Attention](../../squid/core/submissions/infrastructure/repository.py) | Unexpired drafts needing staff attention, excluding attachment retries | Keep this an inbox. A draft can enter repeatedly, expire or be discarded. If staff need an activity log, record entry, exit and reason going forward without retaining private draft contents. |
| [Issues](../../squid/core/builds/application/issues.py) | Published builds matching live checks | Surface recorded `catalogue_issue_*` edits with links to build revisions. Call this “Recent actions”. A build can have several issues, and ordinary edits can clear them. |
| [Corrections](../../squid/core/submissions/infrastructure/recalculation.py) | Unapplied, unexpired proposals | Query applied and expired proposals. Return the computed status from core, show the applied revision or expiry and retain the before/after comparison. Expiry is automatic. |
| [Reports](../../squid/core/reports/infrastructure.py) | Open reports grouped by subject and kind | Page actioned and dismissed reports by resolution time. Start with individual report IDs. Add a resolution ID for future batch decisions so repeat reports stay separate and a takedown can span kinds. |
| [Versions](../../squid/core/builds/infrastructure/compatibility.py) | Pending member results grouped by build and release | Store settlement ID, time and decision with affected results. Direct confirmations also produce confirmed rows, and reviewer IDs can disappear. Show only attributable past reviews. Earlier changes to a pending result were overwritten. |
| [Tags](../../squid/core/builds/application/tag_review.py) | Unresolved names and pending proposals | Allow browsing proposals by current moderation status. Individual build edits survive, but mapping or dropping can reject the same proposal and partially fail. Record the action, target and per-build outcomes together under one operation ID. |
| [Claims](../../squid/core/accounts/models.py) | Pending claims | Page approved and rejected claims by resolution time. Use the filed selection, approved subset and recorded reviewer. The pending review payload loads current owners and private linked identities. Omit those identities from history. |

Discord also has [build checks](../../squid/core/builds/infrastructure/moderation.py)
for incomplete entries, duplicates and failed media. Treat them like Issues.
The [inference inbox](../../squid/core/submissions/application/inference_runs.py)
has its own cleanup policy. Let private inputs expire and link to resulting
submissions where available.

## Implementation order

1. **Fix member access.** Share active and completed status sets in core. In
   [claim queries](../../squid/core/accounts/infrastructure/repository.py),
   separate whose requests are visible from which statuses to return. Today
   supplying an account ID also switches from pending to all statuses. Web takes
   the newest 50 and Discord five, so old outcomes can crowd out pending claims.
   Filter before counting and paging. Ship My requests and claim notifications
   with the account changes.
2. **Expose retained decisions.** Start with builds, corrections, claims and
   reports. Extend [queue discovery](../../squid/core/review_queues.py) with
   supported views. Reuse typed workflow queries and keep pending counts independent.
   Apply the same queue and subject visibility checks on list and detail, including
   hidden builds, staff notes and deleted accounts. A report submission grant alone
   must never reveal the inbox or history.
3. **Fill evidence gaps.** Add case filters and recorded issue actions, then
   capture missing version and tag decisions as they happen. Sort newest decisions
   first with a stable ID tie-breaker. Where only filing time survives, label and
   sort by filing time until closure timestamps are available. Keep unknowns
   explicit. Avoid copying all workflows into a second queue table.

Verify with a partially approved claim later reassigned, a reopened build with
two voting rounds, and two report batches for the same subject. In each case,
the earlier decision should remain readable after current work changes. Check
that archived rows offer no decision controls and never increase pending counts.
