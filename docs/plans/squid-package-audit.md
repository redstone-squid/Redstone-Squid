# Squid package audit

## Priority fixes

| Workflow | Implementation and regression check |
| --- | --- |
| Record exports | JSON and CSV use the same named projections as the manifest. A populated record exercises the integer `category_id` in both encoders. |
| Submission finalization | The worker commits one lease before decoding its input. Corrupt input dead-letters that attempt and the next draft can proceed. Queue metrics include waiting age, in-flight work and dead letters. |
| Discord publication | Build cards, vote cards and initial review sessions use the configured channel and guild IDs. A channel can be missing from the gateway cache and still be a desired destination. |
| Vote closure | Final counts carry unresolved membership lookups into the poll's retry and staff-review transitions. Recounts resolve distinct user identities in bulk across cards. |
| Attachment replacement | HTTP and Discord stage replacement bytes before a revision-checked membership swap. Missing originals, full drafts and conflicting replacements have regression coverage. |

Historical migration replay is a separate open priority. Freeze the backfill transformations and their SQL inputs while preserving validation of previously applied revisions. The detailed reports retain the other structural findings at the audited revision.

## Detailed findings and coverage

| Review | Tracked files inventoried | Evidence |
| --- | ---: | --- |
| Domain modules and their infrastructure | 623 | [Core services, exports, voting and media](squid-core-audit.md) |
| Discord and locale assets | 164 | [Publication, screens and interaction handling](squid-discord-audit.md) |
| HTTP API and shared persistence | 679 | [Route contracts, transactions, migrations and SQL](squid-storage-api-audit.md) |
| Package root, bootstrap and worker | 17 | [Scheduling, health, service lifetimes and adapters](squid-runtime-audit.md) |

The inventory covers the 1,483 tracked files under `squid/` at `a4ebdbefc`. Reviewers traced selected paths in depth and recorded friction even where a design choice still needs usage data. Rotating assignments added findings on final vote counts, lease expiry, upload buffering and replacement. The last targeted follow-ups yielded no further distinct issue. The populated export failure was reproduced locally. Concurrency, live Discord behavior, database costs and historical migration replay were assessed from code, contracts and tests.
