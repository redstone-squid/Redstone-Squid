# Case conversations

Staff and a submission's maintainers talk about it in one conversation, on Discord and on the
website. Staff approve, reject or request changes, and every decision gives its reasons. The
conversation lives in core. Discord threads, DMs and web pages show it.

The first version covers build submissions and edit reviews. Other
[review queues](../../squid/core/review_queues.py), such as reports and credit claims, can
join later.

## Model

[squid/core/conversations](../../squid/core/conversations) holds the core.

- `conversations`: one per build's own review, and one per proposed edit, which also names
  the edit's submission. A build's submission, requested changes and a later take-down share
  one timeline. `awaiting` says whether staff or the author must write next, which orders the
  staff queue. Whether changes are requested is the submission's status, not the
  conversation's.
- `conversation_entries`: a `message` is read by everyone in the conversation, a `note` by
  staff only, and an `event` records a decision, an edit, a resubmission or a reopening, with
  its reasons. A message or note can name the edit-form field it is about. Messages and events never change. A note typed in the forum is edited or deleted
  with its Discord message, since staff who delete what they typed expect it gone.
- `conversation_threads` and `conversation_deliveries`: a conversation's forum post, and each
  entry's message in it. A delivery is claimed before the bot sends with the entry's ID as
  nonce, so a restart resends rather than posting twice. A note typed in the forum is recorded
  as already delivered, so it is not echoed back.

Participants are the build's maintainers and whoever submitted the version. Staff hold
`build.submission.discuss`. A participant who is also staff writes as a participant.

Existing rejection feedback became `rejected` events, and `build_submissions.feedback` is
gone.

Entries are delivered after commit, by a worker subscription. The post reconciler keeps one
card per resource and is the wrong shape for a timeline, so the conversation gets its
own sender. Each sender records the delivery before it sends, as the reconciler does, so a
restart recognizes a message Discord already accepted.

## Staff inbox and general threads

Queue items and conversations stay separate. A queue item means something needs a decision,
and its domain state says so: a pending build, an open report. A conversation means someone
needs a reply. Many queue items have nobody to talk to, such as tag names or version results,
and a report group collects reporters who should not read each other. So conversations waiting
on staff are one more review queue, `cases` ("Replies" on `/review`), longest wait first,
rather than queues being a kind of conversation.

Later, a member may open a thread with the staff team about anything, such as an appeal. It
needs stored participants, since no build supplies them, and an explicit close, since no
decision settles it. Every conversation includes staff; Squid is not a chat between members.

## Names

Every message shows its author's name. People owning their decisions makes the conversation
feel real. A staff member may sign one message or decision as **Staff** in exceptional cases,
such as harassment. The entry still records the author, and staff still see who wrote it.
Anonymity is chosen on each message, never set as a default.

## Discord

**Staff** work in the owner guild. `case_forum_channel_ids` names a private forum with one
post per conversation, opened by the review card's **Discuss** or by the case's first entry.
Its tags say who must write next or that it is decided, so the forum is the staff inbox on
Discord. Only `case_staff_role_ids` can see it. Squid stays the authority: the bot gives that
role to members whose accounts hold `build.submission.discuss` everywhere, and to the bot's
owners, and removes it from everyone else. It syncs within 30 seconds of the permission epoch
moving, and every five minutes for grants that expire. Staff outside the home guild use the
web page: **Discuss** sends them there, and the `case-staff` operator command lists them so
they can be invited. Home-guild administrators see every channel, so all of them must
be people who may read notes. Plain messages in a post become notes. A reply to the author takes a **Reply** button that opens a form, and the
thread marks it "sent to author". Typing is the cheap action, so it must be the safe one. A
staff note must never reach the author by accident.

**Authors** get a DM for each reply or decision, with its own **Reply** button. Free-form DM
replies cannot work, because someone with two open cases cannot say which one they mean.
Authors are never added to a guild thread, so notes and replies stay separate.

The public vote card shows the state, such as "Changes requested", but not the conversation.
Its menu offers **Discuss** to everyone, for edits and new builds alike, and tells anyone but
staff where they can write instead.

Staff get no DM for an author's reply, since the forum already shows new activity. Their
inbox keeps one item per conversation, updated in place. An author may send five messages in a
row before staff write again; any staff entry resets the count, and waiting does not.

## Web

The timeline and a reply box sit on the submission page. Staff start on a note and choose to
reply, as on Discord. Asking for changes and rejecting each open with the reasons that fit
them. Reason titles and guidance reach the site through the vocabulary. A reason that can
point at fields offers the build's edit-form fields; the timeline names them, and while the
request stands the author's edit form lists its reasons and marks those fields. Discord's forms
give reasons without fields.

## Changes requested

A third decision, beside approving and rejecting. Staff give at least one reason.

For a new build, the build stays pending, its
vote closes as cancelled, its submission reads `changes_requested`, and it leaves the pending
moderation queue. The author fixes the build through the normal edit flow. That edit already
requests review, which opens a vote on the new revision, and the same transaction records a
`resubmitted` event that hands the case back to staff. An edit by staff or a maintenance
script leaves the request open. Staff can still approve, reject or ask again meanwhile.

A proposed edit is revised in place, so its conversation carries on. Its vote closes as
cancelled, its submission reads `changes_requested`, and the proposer's submitted draft
reopens. Submitting that draft, or any new edit of theirs to the build, moves the same
submission to a new vote and records `resubmitted`. The submission page offers its author
**Make changes**, and the edit form shows the reasons for either kind.

After `changes_response_days` (30 by default) waiting on the author since staff's last
message or event, an hourly worker job rejects the build or edit with the reason
`no_response`. The timer runs only while the author owes the reply: their message or a
resubmission stops it, and staff's next message starts it again.

## Versions

Saving a build under review as an account adds an `edited` or `resubmitted` event; scripts add
none. Each makes a new version, except that one person's consecutive edits share one. A
resubmitted edit proposal is a new version too. Autosaves in a draft are never shown.

Nothing is stored for a version. [`PostgresConversations.timeline`](../../squid/core/conversations/infrastructure.py)
numbers them while reading, and compares the snapshots in `build_history_states`, or each
round's changes for a proposal.

Voters read the edits, decisions and reasons, but no messages. They are not told who submitted
the build, and for text, names and files they see only that something changed, since earlier
wording may have been removed on purpose. Someone who voted on an earlier version is told so.

## Reasons

One vocabulary for every workflow, in
[reasons.py](../../squid/core/conversations/reasons.py). A reason has:

- a code, with a translated title and guidance telling the author what to do
- the decisions it may be used for: requesting changes, rejecting or taking down for now, and
  later dismissing a report or denying a credit claim
- optional targets: the build category's edit-form fields, so the web edit form can highlight
  them, or the kept build for duplicates

Rule sections and reason groups can come when a picker needs them.

A decision carries one or more reasons and an optional message. Only codes and targets are
stored, so each reader sees reasons in their own language. Messages stay as written. Reasons
live in code rather than staff-editable snippets because they need translations and line up
with review flags. Revisit if staff keep typing the same message.

The system supplies some reasons itself: `duplicate` with the kept build when staff merge
duplicates, `community_vote` when a vote denies a build, and `no_response` from the timeout.
A vote's approval is recorded too, by Squid, with no reason. On a Discord build card, Ask for
changes preselects the reasons that match the gaps the review inbox flags: no evidence,
missing credits or volume, conflicting measurements and failed attachments.

## Order

1. ~~core: reasons, conversations and entries, decision APIs with reasons and request-changes~~
2. ~~delivery: worker subscription, DMs and the inbox~~
3. ~~web: timeline, decision form and replies~~
4. ~~bot: case forum, Reply forms, and the reject and request-changes forms~~
5. ~~merges, vote denials and the timeout record their reasons~~
6. ~~drop `build_submissions.feedback`~~
7. ~~edits can be sent back for changes and revised in place~~

General threads (see above) are the remaining work, deferred until there is demand.
