# Case conversations

Staff and a submission's maintainers talk about it in one conversation, on Discord and on the
website. Staff approve, reject or request changes, and every decision gives its reasons. The
conversation lives in core. Discord threads, DMs and web pages show it.

The first version covers build submissions and edit reviews. The schema keys conversations by
any [review queue](../../squid/core/review_queues.py) subject, so reports, credit claims and
the other queues can join later without a migration.

## Today

`build_submissions.feedback` holds one optional note from a web decision or a take-down. The
Discord **Reject** button, duplicate merges and vote denials leave none. Only the web
submission page shows it, so DMs and the inbox say "Build #N was rejected." with nothing more.
Nobody can ask the submitter a question without deciding.

## Model

- `conversations`: subject kind and ID, and a state of `waiting_on_staff`,
  `waiting_on_author` or `closed`. The state orders the staff queue.
- `conversation_entries`: append-only. Each has an author account, an origin (web or
  Discord), a visibility (`participants` or `staff`) and a kind:
  - `message`: a reply the participants read
  - `note`: staff only
  - `event`: requested changes, the author's edit to a revision, an approval or a rejection,
    with the decision's reasons
- `conversation_deliveries`: the Discord messages an entry was mirrored to, so edits and
  deletions follow it

Participants are the build's maintainers (`Build.maintainer_account_ids`), the same people
told about its outcome, plus staff holding the review nodes. The `feedback` column moves into
`rejected` events and is then dropped.

Entries are delivered after commit, by a worker subscription. The post reconciler keeps one
card per resource and is the wrong shape for an append-only log, so the conversation gets its
own sender. Each sender records the delivery before it sends, as the reconciler does, so a
restart recognizes a message Discord already accepted.

## Names

Every message shows its author's name. People owning their decisions makes the conversation
feel real. A staff member may sign one message or decision as **Staff** in exceptional cases,
such as harassment. The entry still records the author, and staff still see who wrote it.
Anonymity is chosen on each message, never set as a default.

## Discord

**Staff** work in one home guild, set by a runtime setting with its case channel. Each
conversation gets a private thread there, linked from the review card. Plain messages in the
thread become notes. A reply to the author takes a **Reply** button that opens a form, and the
thread marks it "sent to author". Typing is the cheap action, so it must be the safe one. A
staff note must never reach the author by accident.

**Authors** get a DM for each reply or decision, with its own **Reply** button. Free-form DM
replies cannot work, because someone with two open cases cannot say which one they mean.
Authors are never added to a guild thread, so notes and replies stay separate.

The public vote card shows the state, such as "Changes requested", but not the conversation.

## Web

The timeline goes on the existing submission page. Staff switch between a note and a reply.
Authors see participant entries only. The inbox and its API carry the entry's text, and the
reasons when the entry is a decision.

## Changes requested

A third decision beside approve and reject. The build stays pending and the conversation
waits on the author. The author fixes the build through the normal edit flow, not by
attaching files to a message. The edit is recorded as an event, and the case returns to the
queue.

- An edit already cancels a pending build's open vote (see `withdraw` in
  [decisions.py](../../squid/core/submissions/application/decisions.py)). Requesting changes
  closes the vote as well, and resubmitting opens one on the new revision.
- After a configurable number of days with no edit or reply, the build is rejected with the
  reason "no response". Any author activity restarts the timer.

## Reasons

One vocabulary for every workflow. A reason has:

- a code, with a translated title and guidance telling the author what to do
- a group: evidence, media, measurement, rules, duplicate, scope, conduct or other
- the decisions it may be used for, such as requesting changes, rejecting, taking down,
  dismissing a report or denying a credit claim
- optional targets: edit-manifest field keys such as `schematic` (the keys `SimpleIssue`
  already uses, so the web edit form can highlight them), a build for duplicates, or a
  [door rules](../door-rules.md) section

A decision carries one or more reasons and an optional message. Only codes and targets are
stored, so each reader sees reasons in their own language. Messages stay as written. Reasons
live in code rather than staff-editable snippets because they need translations and line up
with review flags. Revisit if staff keep typing the same message.

The system supplies some reasons itself: `duplicate` with the kept build when staff merge
duplicates, `community_vote` when a vote denies a build, and `no_response` from the timeout.
A Discord card opened from a review queue preselects the reasons that match its flags.

## Order

1. core: reasons, conversations and entries, decision APIs with reasons and request-changes
2. delivery: worker subscription, DMs and the inbox
3. web: timeline, decision form and replies
4. bot: home-guild thread, Reply forms and the reject and request-changes forms
5. merges, vote denials and the timeout record their reasons
6. move `feedback` into events and drop the column

## Open questions

- How the home guild's thread finds staff who lack review grants in that guild but hold them
  globally.
- Whether an edit review that requests changes edits the proposed change in place or opens a
  new edit review.
