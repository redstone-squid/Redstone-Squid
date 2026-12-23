# Squid package audit

## Fixes since the review

| Workflow | Implementation and regression check |
| --- | --- |
| Record exports | JSON and CSV use the same named projections as the manifest. A populated record exercises the integer `category_id` in both encoders. |
| Submission finalization | The worker commits one lease before decoding its input. Corrupt input dead-letters that attempt and the next draft can proceed. Queue metrics include waiting age, in-flight work and dead letters. |
| Discord publication | Build cards, vote cards and initial review sessions use the configured channel and guild IDs. A channel can be missing from the gateway cache and still be a desired destination. |
| Build timings | Each Discord card section renders its own fields. Extender reset times appear on the card, and search indexes resets for both entrances and extenders. |
| Vote closure | Final counts carry unresolved membership lookups into the poll's retry and staff-review transitions. Recounts resolve distinct user identities in bulk across cards. |
| Attachment replacement | HTTP and Discord stage replacement bytes before a revision-checked membership swap. Missing originals, full drafts and conflicting replacements have regression coverage. |
| Preview leases | The preview worker claims each request when its turn comes, so no request spends its lease waiting for earlier renders. |
| Edit outcome retention | Expired edit outcomes have their own maintenance job, which logs its own count and fails independently of idempotency retention. |

Historical migration replay is a separate open priority. Freeze the backfill transformations and their SQL inputs while preserving validation of previously applied revisions.

## Findings at `a4ebdbefc`

The review inventoried 1,483 files under `squid/` and reproduced the record export failure locally.
The reports describe the code at that revision. Live Discord delivery, production query costs
and historical migration replay still need separate verification.

| Review | Tracked files inventoried | Evidence |
| --- | ---: | --- |
| Domain modules and their infrastructure | 623 | [Core services, exports, voting and media](squid-core-audit.md) |
| Discord and locale assets | 164 | [Publication, screens and interaction handling](squid-discord-audit.md) |
| HTTP API and shared persistence | 679 | [Route contracts, transactions, migrations and SQL](squid-storage-api-audit.md) |
| Package root, bootstrap and worker | 17 | [Scheduling, health, service lifetimes and adapters](squid-runtime-audit.md) |
