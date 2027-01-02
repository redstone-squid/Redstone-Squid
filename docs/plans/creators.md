# Creators without accounts

A **creator** is a public person: a page, names, handles and credits. An **account** is how
someone signs in, with its permissions and settings. A creator may have no account.

All of this is built on local master and not deployed. Agreed on 2027-01-02.

## Rules

- A credit keeps what the source said (name, platform, ID, role). Which creator it belongs to is
  a separate fact, as it is for accounts now.
- A bare name is not a creator. Two people can share one, so it stays a name until someone
  connects its credits.
- "Unknown" and "Common design" are never creators.
- An unverified handle never signs anyone in and never grants control of a creator.
- Once an account owns a creator, only that account edits it. Staff can moderate it.

| | Unclaimed creator | Claimed creator |
| --- | --- | --- |
| Signed-in member | Suggest | Report |
| Staff | Edit, settle suggestions, merge, undo merges | Moderate |
| Owner | | Edit |

## Model

**`creators`**: public ID, display name, bio, pronouns, hidden, avatar, revision, and a nullable
unique `account_id`. Every account has one. `merged_into_id` names the creator it was merged into, and
`canonical_id` the end of that chain. A `provisional` creator was proposed with a suggestion and is
not public until staff approve it.

**`creator_handles`** holds what identifies a creator elsewhere without proof: platform, value, stable
ID when known, and `public` or `staff` visibility. A linked sign-in identity is the verified handle, so
it is not copied here. Platform and stable ID are unique together, so one Discord user cannot belong to
two creators. With `SQUID_YOUTUBE_API_KEY` set, suggesting or approving a YouTube handle looks up the
channel's ID and current handle.

**`build_credits`** has `creator_id` and `proposed_creator_id`. A credit belongs to its explicit
creator, then to whoever has its stable ID, then to nobody. The SQL function `credit_creators` is the
one rule for this and for whether the public may know. A matching username is only ever a suggestion,
because usernames change hands.

**`creator_suggestions`** is one table for details, merges, credits and creators to add, with the
source and who suggested it. Staff edits are filed there already approved, so the history has one
source.

### Merging

A merge only sets `merged_into_id` and recomputes `canonical_id` for the creators below it. Handles,
credits, follows and collection entries stay where they are and resolve through `canonical_id`. Undo
clears the pointer. Old public IDs redirect the same way, which replaces `public_account_redirects`.
Readers must remove duplicates: someone following both creators gets one notification.

A merged group has at most one account, and its creator is the canonical one. Merging two claimed
creators therefore means merging their accounts, which needs proof of both and cannot be undone.
If one is claimed, its owner confirms the merge. Staff can decide after 14 days without an answer.

### Claiming

Claiming merges an unclaimed creator into the account's own.

- Linking a Discord or Java ID that an unclaimed creator already has moves that handle to the account
  and offers the rest of the page. Accepting needs no review, since staff approved the handle.
- Any other match files a "Same person" suggestion.

The new owner sees every handle added about them, including staff-only ones, and decides what stays.

### Privacy

- Publish a handle when the person has presented it as theirs, such as a channel linked in their own
  post. A connection someone worked out stays staff-only. Reviewers choose the visibility when they
  approve, so "correct, but not public" is an answer.
- The public API and suggestions never reveal that a typed handle matches a staff-only one. Reviewers see it.
- Removing a handle at the person's request stores a keyed digest of it. The same handle cannot be
  suggested again, and we do not keep its text.
- Someone without an account can ask staff to hide the page or remove a handle. The page says how.
- Account deletion keeps its two choices for credits. It erases the owned creator's details and the
  handles of every creator merged into it, and stores their digests.

### Who changed what

Each creator has a public history, like a wiki page: what changed, its source, who suggested it and
who approved it. People with `account.claim.approve` settle suggestions. Three things stay out of the public history:
staff-only handles, handles removed for privacy (the entry goes too), and suggestions that are pending
or rejected, which are unchecked statements about a real person. Hiding a creator hides its history.
Suggestion forms say that the suggester's name will be shown.

## Submission form

People and bare names are one search. A chosen person is linked, and "Name on this build" can differ
from their own name. A named credit without a claimed creator also takes accounts and links, and how the
submitter knows. The source is optional here.

These details stay as typed in the draft. Saving the build files them as suggestions tied to it, and the
stored credit drops them. An edit under vote files them once it is applied. Approving a build leaves
them in the queue. Rejecting it closes them and removes people proposed only there. Staff can settle
them on the submission page or in People.

The bot's credit editor does the same. Inference adds YouTube and GitHub addresses that a post gives for
a person, with the lines that do as the source.

## Other screens

- **Creator page**: shows handles, and "Suggest a change" when unclaimed. Never implies an unclaimed
  person is a member here.
- **Credited name page**: its claim button becomes "Who is this?", with "Me", "Someone listed here" and
  "Someone new".
- **Review**: Claims becomes **People**. Each item shows the evidence, affected builds and current
  owners. Recent merges have Undo.
- **Settings**: handles replace linked identities and links in one list. Only verified ones sign in.

## Migration

The split is incompatible, so the site answers 503 while it migrates and `just rollback` cannot return
to the earlier release. The Minecraft plugin must be updated with it.

- **Keep public IDs.** A creator takes its account's `public_account_id`, so page links, follows and
  drafts stay valid. Retired IDs become creators merged into the survivor.
- **Do not reuse internal IDs.** Start `creators.id` well above `accounts.id`, so code that mixes them up
  fails instead of finding the wrong person.
- **Rewrite stored credit JSON.** Drafts, change operations, staged edits, proposals, reviews,
  inference runs and finalization payloads can hold `proposed_account_id`. `Credit.from_json` ignores
  unknown keys, so a missed one silently loses the nomination. Finalization payloads also store their own
  hash, which must be recomputed.
- **Leave build history alone.** Old snapshots keep `account_id`, new ones have `creator_id`, and the
  redaction functions must read both. A missed case leaves a deleted person's name in history.
- **Avoid a reindex.** Build documents index public IDs, which do not change. Backfilling credits must not
  fire the history and search triggers for every build.
- **Create no creators in bulk.** Credits with an ID but no account keep grouping by that ID until someone
  adds details. The one exception is the designers whose accounts Flying Machine DB already publishes
  (`scripts/fmdb_creators.py`).

Every new foreign key needs an entry in the [account deletion](../account-deletion.md) and merge
architecture tests, and handles and suggestions belong in the account download.
