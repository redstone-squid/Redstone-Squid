# Squid package audit

## Where to start

| Priority | User-visible consequence | First change to verify |
| --- | --- | --- |
| Record exports | Both JSON and CSV fail on the first populated row. | Give the row and its schema one definition. Exercise both encoders with a real category. |
| Submission finalization | A damaged row can keep unrelated drafts waiting while worker readiness stays green. | Isolate integrity failures per job. Check that the next valid draft completes and staff can find the damaged one. |
| Discord publication | A temporary channel-cache miss can cause the reconciler to delete a reachable build card. | Preserve configured destinations across failed lookups. Test an uncached channel that HTTP can resolve. |
| Vote closure | A readable card with an unresolved member lookup can produce a final tally that omits an observed reaction. | Carry the lookup failure into the final-count retry decision. |
| Attachment replacement | An HTTP request can fail after adding the replacement. Drafts at the file limit cannot swap attachments. | Reuse the staged, revision-checked membership swap already used by Discord. |
| Database migrations | Historical backfills depend on current feature implementations. The revision digest omits referenced SQL content. | Freeze the transformation and its inputs before redesigning the feature that supplied them. |

## Detailed findings and coverage

| Review | Tracked files inventoried | Evidence |
| --- | ---: | --- |
| Domain modules and their infrastructure | 623 | [Core services, exports, voting and media](squid-core-audit.md) |
| Discord and locale assets | 164 | [Publication, screens and interaction handling](squid-discord-audit.md) |
| HTTP API and shared persistence | 679 | [Route contracts, transactions, migrations and SQL](squid-storage-api-audit.md) |
| Package root, bootstrap and worker | 17 | [Scheduling, health, service lifetimes and adapters](squid-runtime-audit.md) |

The inventory covers the 1,483 tracked files under `squid/` at `a4ebdbefc`. Reviewers traced selected paths in depth and recorded friction even where a design choice still needs usage data. Rotating assignments added findings on final vote counts, lease expiry, upload buffering and replacement. The last targeted follow-ups yielded no further distinct issue. The populated export failure was reproduced locally. Concurrency, live Discord behavior, database costs and historical migration replay were assessed from code, contracts and tests.
