# Creators without accounts

A **creator** is a public person: a page, names, handles and credits. An **account** is how
someone signs in, with its permissions and settings. Today they are one row, so we cannot show
that a credited Discord user also runs a YouTube channel until they sign in and say so.

Not started. Agreed on 2027-01-02: the split, and that staff can edit creators nobody has claimed
while everyone else suggests changes to them.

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

**`creators`** replaces `account_profiles`: public ID, display name, bio, pronouns, hidden, avatar
handle, revision, and a nullable unique `account_id`. Every account gets one, as it gets a profile
now. `merged_into_id` names the creator it was merged into, and `canonical_id` the end of that chain.

**`creator_handles`** holds everything that identifies a creator elsewhere: platform (Discord, Java,
Bedrock, YouTube, GitHub, website), value, stable ID when known, URL, label, `public` or `staff`
visibility, and its source. It replaces profile links and the public half of `account_identities`.
A verified handle points to its identity, which keeps only the proof used to sign in.
Platform and stable ID are unique together, so one Discord user cannot belong to two creators.

**`build_credits`** swaps `account_id` and `proposed_account_id` for `creator_id` and
`proposed_creator_id`. Resolution keeps its order: an explicit creator, then a handle with the
credit's stable ID, then nobody. A matching username is only ever a suggestion, because usernames
change hands. `attributed_credits` stays the one public rule and returns canonical creators. A
staff-only handle does not attribute credits publicly, just like a private identity today.

**`creator_suggestions`** replaces `creator_alias_claims`. Each has a source link or a short
explanation, the suggester, and one of these requests:

- **Detail**: add, correct or remove a name or handle.
- **Same person**: merge two creators.
- **Credits**: give selected credits to a creator, which can be a new one. "These are mine" is this
  request for the suggester's own creator. It keeps the snapshot of selected credits and the partial
  approval that claims have now.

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

[`CreditsField`](../../web/src/features/submissions/CreditsField.svelte) can only store a plain name
or nominate an account. The form is where people know who made something, so it should take
everything they know. New builds and edits share this field.

**Finding someone.** Suggestions list creators, claimed or not, then bare credited names. A second
line tells apart people with the same name: public handles and the number of builds. Typing or pasting
a YouTube URL, Discord ID or Java UUID finds the creator with that public handle. If there is none,
the field offers to add it as a detail instead of crediting a URL as a name.

**A chosen creator** shows their name and public handles under the field, so the submitter can see
they picked the right person. "Name on this build" can differ from the creator's own name without
unlinking them, which renaming does today.

**Adding details.** A named row without a claimed creator has **Add details**: a platform and value
per line, recognised from a pasted URL, and where the submitter learned it. For a bare name
this proposes a new creator. For an unclaimed creator it proposes new handles. A claimed creator shows
"Managed by its owner" instead. Details stay collapsed, since most credits need only a name.

```
Credits
[ Foo                        ] [Creator v] [...]
  YouTube   youtube.com/@foo            [x]
  Discord   foo_builds                  [x]
  + Add another
  How do you know?  [ Linked in the video's description ]
```

**After submitting.** Draft answers carry details beside the credit. Submitting turns them into
suggestions tied to that submission, and the build keeps only the credit. The review page extends
[`SubmissionNominations`](../../web/src/features/catalogue/creators/SubmissionNominations.svelte):
for each person, the proposed creator, new handles with their source, possible matches, and a choice of
public, staff-only or reject. Approving the build does not approve details nobody settled. They stay
in the queue, which also covers builds approved by vote. Rejecting the build closes suggestions for
creators with no other credit.

Parsing handles, finding matches and filing suggestions belong in core. The bot's
[`CreditEditor`](../../squid/bot/submission/ui/credits.py) uses the same functions and gains creator
search and **Add details**. Its "Add identity reference" form goes away. Inference can propose details
it finds in a post, quoting the message as the source.

## Other screens

- **Creator page**: shows handles, and "Suggest a change" when unclaimed. Never implies an unclaimed
  person is a member here.
- **Credited name page**: its claim button becomes "Who is this?", with "Me", "Someone listed here" and
  "Someone new".
- **Review**: Claims becomes **People**. Each item shows the evidence, affected builds and current
  owners. Recent merges have Undo.
- **Settings**: handles replace linked identities and links in one list. Only verified ones sign in.

## Steps

Each step can ship alone.

1. **Split the tables with no visible change.** Move profiles, links, credits, claims, collections and
   redirects to creators. Rename `proposed_account_id` to `proposed_creator_id`. While rewriting this
   code, do the cleanup below.
2. **Staff editing.** Unclaimed creators, several handles, merge and undo, and creator pages for them.
3. **Submission form.** Creator search and "Name on this build", then details and their review. Web
   first, then the bot.
4. **Suggestions from everywhere else**, the People queue, and claiming through a linked ID.
5. **Inference** proposes details.

## Clean up in the same pass

Step 1 rewrites all of this code anyway. Do the renames and deletions as separate commits before the
migration, so the migration's diff shows only the split.

**One rule for ownership.** `build_credit_accounts()` in SQL and `attributed_credits()` in Python both
decide who owns a credit, and some queries join both. Keep one SQL view that returns the
creator and whether the public may know. Everything else filters it.

**One list of platforms.** `IdentityProvider` says `java` where `CreditKind` says `minecraft_java`, so
the translation is written out in three SQL functions and three Python modules. Use one `Platform`
enum. `CreditKind` then only says whether a credit is a name, a platform reference, unknown or common.

**One word per thing.** "Alias", "credited name" and "creator name" are the same thing, and "creator"
sometimes means an account. Use *credited name* for the spelling and *creator* for the person.
`/creator-aliases` becomes `/credited-names`, creator pages move from `/accounts/{id}` to
`/creators/{id}`, and `records.domain.credit.BuildCredit`, which has nothing to do with people, gets
another name.

**Split `accounts`.** Its service has 818 lines and its repository 1,369, covering sign-in, profiles,
claims, merges and verification codes. Creators, handles, suggestions and attribution become
`squid/core/creators`. Builds use it directly, so `BUILD_CREDITS` no longer needs to be a
hand-written copy of the table.

**Fewer ways to say where a credit came from.** `attribution` has four values, but only
`assumed_sender` changes behaviour. Nothing writes `confirmed`, and `legacy` is only set when
`Build.creators_ign` is assigned. Keep `explicit` and `assumed_sender`.

**Suggestions in one search.** Forms query `creators` and `creator_profiles` and join the results
themselves. Return people and bare names from one source, with the second line described above.

**Delete what no longer does anything.**

- `account_source = 'conflict'`, which nothing writes.
- `CreatorProfile`, which duplicates `PublicCreatorProfile`. Only the claim conflict error uses it, to
  name the current owner, but nothing passes it the owner's public ID, so the name never appears.
  Show the reviewer the owner again.
- `CreditPreview`'s contested state and the docstrings about linking claiming aliases. Linking has not
  done that since ownership moved to credits.
- The empty `selected_credits` path for old claims, after the migration fills in or closes them.

**Fix the Minecraft link prompt.** `_preview_link` never fills `credit`, so the bot always says linking
reattributes nothing. Count the credits whose stable ID matches. This one can ship before the rest.

## Migration

Step 1 is one incompatible migration, so the site answers 503 while it runs and `just rollback`
cannot return to the earlier release. Supporting both schemas would mean keeping two owners in step on
every credit.

- **Keep public IDs.** A creator takes its account's `public_account_id`, so page links, follows and
  drafts stay valid. Retired IDs become creators merged into the survivor.
- **Do not reuse internal IDs.** Start `creators.id` well above `accounts.id`, so code that mixes them up
  fails instead of finding the wrong person.
- **Rewrite stored credit JSON.** Drafts, change operations, staged edits, proposals, reviews,
  inference runs and finalization payloads can hold `proposed_account_id`. `Credit.from_json` ignores
  unknown keys, so a missed one silently loses the nomination. Make it reject the old key.
- **Leave build history alone.** Old snapshots keep `account_id`, new ones have `creator_id`, and the
  redaction functions must read both. A missed case leaves a deleted person's name in history.
- **Avoid a reindex.** Build documents index public IDs, which do not change. Backfilling credits must not
  fire the history and search triggers for every build.
- **Create no creators in bulk.** Credits with an ID but no account keep grouping by that ID until someone
  adds details.

Rehearse with `just rehearse`. Compare before and after: each public ID's builds, names and links, the
creator count, pending claims, and who owns each credit. Every difference needs an explanation.

Every new foreign key needs an entry in the [account deletion](../account-deletion.md) and merge
architecture tests, and handles and suggestions belong in the account download.
