# Account deletion

A creator deletes their account with `DELETE /v1/accounts/me`. The community
records they contributed stay; nothing left behind identifies them.
[The architecture test](../tests/architecture/test_account_deletion.py) gives
every foreign key to `accounts` one of the dispositions below, so a new table
must choose one before it lands.

[A second test](../tests/architecture/test_personal_data.py) covers people recorded by a Discord ID or username,
and checks that the account download includes what we store.

## Tombstone, not row deletion

Deletion keeps the `accounts` row, sets `deleted_at`, and clears its consent
receipt. `delete_account` in `squid/core/accounts/infrastructure/account_deletion.py`
then erases or unlinks everything else in one transaction, so the `ondelete`
rules never fire. A hard delete would fail on a dozen `RESTRICT` references, and
`CASCADE` on `votes` would silently change closed results.

A tombstone answers to no public ID, so its creator page and merge redirects
return 404. Signing in again with the same Discord or Minecraft identity creates
a new account, because the identities are erased.

## Before deleting

While signed in, download your account records from `GET /v1/accounts/me/export`. The
download includes your activity, drafts, and account-access history. Add `?format=csv`
for a ZIP of CSV tables. It lists attachment metadata and includes signed-in download
paths for available processed draft media. Save any media you need before deleting
the account. The archive has a 16 MiB limit.


- **Recent sign-in.** The browser session must be under ten minutes old, the
  same window a merge uses. CLI devices, API keys, and impersonation cannot delete.
- **Settled reviews.** Deletion is refused while the account has a pending build,
  a pending edit proposal, a draft being processed or finalized, or a vote it
  opened that has not closed. There is no way to withdraw a submission yet, so
  the user waits for review.

## What happens to each reference

- **Erased.** Their creator page and its place in others' collections, identities, the language saved for their Discord IDs, sessions, CLI devices, API keys they own,
  Minecraft server installations and grants, notification state, catalogue
  preferences, build favourites, saved filters, unsaved build edits, scheduled polls, time zone, their pending suggestions about
  creators, handles on their creator and on those merged into it, permissions granted to them, editor seats on
  others' drafts, and their unsubmitted drafts, even shared ones.
- **Kept on the tombstone.** Builds they submitted, review history, drafts
  behind submitted builds, votes they opened, ballots (still counted), and staff
  actions such as grants, tags, and settings changes.
- **Unlinked.** Approved suggestions they made lose their name. Credits that name the account
  follow the `credits` parameter: `keep_name` turns them into plain name credits
  with no provider subject, and `remove` deletes them and renumbers the rest.
  Removing avoids a shared "Deleted creator" name, which would become a creator
  page of its own.
- **Redacted.** Attributable credits in earlier build revisions display
  "Deleted account" with their provider identifiers removed.
- **Swept.** Schematic sources and inference runs are deleted by their existing
  sweeps once no remaining draft refers to them.

## What remains elsewhere

- Discord messages the bot indexed keep their authors.
- Starboard reactions, and votes cast before the voter had an account, keep their Discord IDs.
  The bot stores these for any Discord user, with or without an account.
- Backups and logs expire on their own schedule.
