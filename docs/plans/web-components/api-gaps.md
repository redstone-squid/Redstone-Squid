# API changes the UI needs

The UI is designed for what users need; these are the API changes that design requires. Screen IDs refer to [screens.md](screens.md). Build a screen only after its items land, rather than bending the screen to the current API.

Items are grouped by area. Their numbers are stable so screen designs can refer to them.

### Patterns and restrictions

Patterns and restrictions get their own pages, `/patterns` and `/restrictions`, replacing the single tag glossary (screens P11, P12 and P19–P21). `/tags` keeps community tags and a search across every kind. A pattern is what a door looks like, so its page leads with a picture; a restriction is a rule, usually one tier of a family, so its page leads with the definition and the tiers.

112. **Families (P19, P20).** A tier page explains its family, but tiers carry only `broader` and `narrower`. Give each restriction a nullable `family` with `key`, `name` ("Seamless") and a Markdown `description` shared by its tiers, such as the rules' seamless comparison table.

## Finished

### Patterns and restrictions

107. **Groups and rules order.** Pattern summaries have a `group` for door block arrangement, door block composition, hallway arrangement, hallway composition or modifiers. Restrictions use `restriction_type`. `GET /v1/tags?sort=rules` orders each section by official rank.
108. **Tier families.** Summaries carry direct `broader` IDs. Detail returns direct `broader` and `narrower` neighbours as `{id, slug, name}`. Build and current all-time record counts include narrower tiers. Builds show the most specific assigned tier in their titles and labels. Broader tiers remain available in filter choices.
109. **Build kinds.** `applies_to` lists the build kinds covered by a tag.
110. **Pattern pictures.** Summaries and detail carry a nullable `illustration` with closed and open image URLs. When a pattern has no reference render, `example` supplies the newest current all-time holder with a public preview, or null when none qualifies.
111. **Definitions.** Official tag descriptions and `rules_anchor` identify the relevant rules subsection. The rules have matching anchors.

### Search

61. **Tag links (P2).** Tag hits carry the canonical `slug` for their detail route.
62. **Record hit types.** Search returns `RecordCriterion` and the same nullable `RecordRelease` as record listings. A null release denotes all time.

19. **Search response additions.**
    - `filters` lists the parsed query's clauses, each `{kind, field, operator, value, negated, text, without}`. `without` is the normalized query with that clause removed, so a chip removes itself by navigating there, even inside an OR group, and the client never edits query text.
    - Syntax errors stay a 400 `INVALID_QUERY` with `context.position` and `context.suggestions`. The parser stops at the first error, so the query box shows one error at a time.
    - `?counts=true` adds `counts: {all, builds, records, metadata}` for the scope tabs, each null when the query cannot run in that scope. Counts include every match before grouping, while a ranked page's `total` stops at the ranked candidates. Clients request counts with the first page only.
    - Records-table columns come from item 18's `metric` fields rather than the page, so they stay put while paging.
    - `?distributions=width,opening_time` adds a histogram per requested field in blocks or game ticks. Each histogram has `kind: "histogram"` and up to 20 occupied `bins` with inclusive `from`, exclusive `to`, and a distinct matching document count. Missing measurements contribute nothing. A record with qualifying holders in several bins contributes once to each.
    - Inclusive `width_min`, `width_max`, `opening_time_min`, and `opening_time_max` filter hits and scope counts. Each histogram keeps the typed query and the other control, ignoring its own bounds, grouping, ranking limits, and pagination.

### Collections

103. **Collection headers (P18, A10, P13).** Collection lists page by last edit. Headers include the visible owner, description (up to 500 characters), update time, entry count and up to four build thumbnails. Only the owner counts unavailable entries.
104. **Entry cards (P18).** Each visible target has a card with its build summary, record name and holders, creator profile or tag definition. Unavailable entries appear only to the owner, with a null target and card.
105. **Picker membership.** Filter `GET /v1/collections` by one target ID to receive its nullable `entry_id` on each collection. Duplicate adds return 409 `COLLECTION_DUPLICATE_ENTRY`. Creating a collection with `first_entry` saves both together.
106. **Collection limits.** Adding beyond 500 entries returns 409 `COLLECTION_ENTRY_LIMIT`. Creating beyond 200 collections returns 409 `COLLECTION_LIMIT`.

55. **Pagination.** Independently browsable collections return `{items, total, next, prev}`. Keep the filters, sort and page size when following an anchor. Replace the current selector with the neighbour’s parameters. A null anchor ends traversal. The total counts matches before pagination and may change between reads.
    - Seekable lists default to opaque cursors. Each carries the sort value and ID. Deleting the boundary row is safe, an exhausted queue returns an empty page, and backward pages preserve display order. A malformed or wrong-sort cursor returns 400 `INVALID_PAGE_CURSOR`. Restart at the first page.
    - Numbered pages send `offset=(page-1)*page_size`, including zero. The maximum offset is 10,000, and page size is 1–50. Send at most one selector. Ranked search uses offsets. Completions use `limit` and a caret position.
    - Public pages support `ETag` and `If-None-Match`. Personalized pages use `Cache-Control: no-store`. Bounded editor snapshots, embedded attachments, and option catalogues are read as a whole. Sequence-based sync is separate.
56. **Filters and sorts.** Each pageable repository collection exposes descending `id` for stable traversal with unchanged membership. Named display orders serve the resource, such as `highest_rank` for permission roles and `release` for versions. Moving sort values or changing membership may skip or repeat rows. Search accepts catalogue field names with an optional descending `-` prefix.
    - Repeated selections on a single-valued field match any selected value. Different fields must all match. IDs use `<thing>_id`, and `me` selects the caller. Text search uses `q` on search and picker endpoints.
    - Invalid enum parameters return 422 with a field issue under `/query`. An unsupported search sort returns 400 `INVALID_QUERY` with the allowed fields.

### Identity, session and permissions

56. **OAuth error locale.** Carry the sign-in locale through OAuth state so callback errors return to the localized sign-in page.
57. **List Minecraft grants.** A4 lists active grants with origin, Paper installation label and expiry via `GET /v1/minecraft/auth/grants`.
58. **`GET /v1/session`** supplies one snapshot for the server render and header island. The island reuses the snapshot on hydration.
    - Return `{user: {id, display_name, avatar_url} | null, permissions: string[], counts: {unread_notifications: int, drafts: int, drafts_needing_attention: int, review_queue: int | null}}`. Permissions are effective global node names.
    - A missing or expired cookie returns 200 with a null user, empty permissions, zero personal counts and a null review queue. The queue count is null whenever the viewer lacks access and zero when a visible queue is empty.
    - A local PostgreSQL benchmark of the signed-in staff endpoint measured 6.2 ms median and 7.6 ms p95 over 25 warm requests, with 10,000 builds (1,000 pending) and 10,000 drafts (10 owned).
59. **Detail responses include a nullable `viewer`** so one request supplies the controls for the resource. Anonymous callers get null. Keep personalized responses out of shared caches and enforce each permission on the action itself.
    - `BuildDetail.viewer` includes `can_edit`, `can_review`, `can_download_private_schematics`, a map of followed public account IDs to subscription IDs, and the caller’s nullable `ballot`. The vote session belongs to the build (item 6).
    - `PublicRecordDetail.viewer` includes a nullable `subscription_id`. `PublicAccountDetail.viewer` includes a nullable `subscription_id`, `is_self` and `can_claim`. Claims select build credits under a printed name (item 26). `TagDetail.viewer` includes a nullable `filter_subscription_id`.
60. **`GET /v1/auth/providers`** returns configured providers as `[{id}]` in display order. A1 uses the stable provider slug for its localized sign-in button. A3 combines discovery with `/me` identities and calls `POST /v1/auth/{provider}/link` with the browser CSRF token. Navigate to the returned `authorization_url`. The callback requires the account that started linking and reports `identity_in_use` if a different account owns the identity.
61. **Callback failures return to A1** with a stable `auth_error` query parameter. Use `cancelled` for provider denial, `invalid_state` for missing, expired or mismatched state, and `provider_unavailable` for provider failures. Consume and validate state even on denial. Only a validated attempt can carry its saved return destination into a retry. Successful sign-in retains the existing return redirect. A link that finds its identity on another account returns to the linking page instead (item 70).
68. **Link Minecraft from the web (A3).** `POST /v1/accounts/me/minecraft-link/preview` with the `/link` code holds it for three minutes and returns the player's UUID and name with a `reservation_token`. `POST /v1/accounts/me/minecraft-link` with the code, token and the `privacy_notice_version` the user accepted links the player and returns the same result as a name refresh. Both need the browser session itself, not impersonation. A notice version other than the current one is 409 `CONSENT_VERSION_STALE`; a player that conflicts with the account's Java identity, or belongs to another account, is 409 `ACCOUNT_ALREADY_LINKED` at preview. Wrong codes share the bot's lockout, charged to the account's Discord identity.
69. **Last sign-in identity (A3).** Unlinking refuses with 409 `LAST_IDENTITY` the account's last identity that can sign in (Discord today), and its last identity of any kind. Each `IdentityDetail` carries `can_unlink`, so A3 disables the button instead of waiting for the 409.
70. **Merge on link conflict (A3).** When a link callback finds the identity on another account, it offers that account for merging into the caller's and returns to the linking page with `auth_error=identity_in_use&merge_offer={account_id}`. The offer is a merge ticket without a code that only the linking account can redeem, for ten minutes; it replaces any merge code the other account had. `GET /v1/accounts/me/merge-offers/{id}` previews it like a merge code, and `POST` to the same path completes it. Completing needs a browser sign-in from the last ten minutes, or 403 `RECENT_SIGN_IN_REQUIRED`; `/v1/session` returns `signed_in_at` so the page can send the user to sign in again first.
71. **Browser sessions (A4).** `GET /v1/auth/sessions` pages the account's signed-in browsers with `current`, `signed_in_at`, `last_seen_at`, `expires_at`, and `browser` and `platform` product names read from the user agent (null when unrecognized). `DELETE /v1/auth/sessions/{id}` signs out one, clearing the cookies when it is the current one, and `DELETE /v1/auth/sessions/others` signs out the rest. These need the browser session itself, not impersonation. `last_seen_at` is written at most once a minute.
72. **Minecraft challenge preview (L2).** `GET /v1/minecraft/auth/challenges/approval?user_code=` returns the player's UUID, origin, Paper server label, expiry, `approved_at` and `owned`, whether the caller has linked the player. `player_name` is the caller's verified name for it, so it is null when `owned` is false and approval would answer 403. Unknown, spent and expired codes fail as approval does.

### Builds

102. **Build tag choices (P4).** `GET /v1/builds/choices` lists patterns, restrictions and showcase tags with availability under the other filters.

5. **Build summaries.** Cards receive the subtitle, typed category and status, creator names with nullable public IDs, and current and former record counts. External preview dimensions can be unknown.
6. **Submission detail.** Submitters and reviewers open `GET /v1/submissions/{id}`. The account portfolio lists published builds by credit at `GET /v1/accounts/me/builds`.
7. **Build detail.** P5 receives current and former records, a typed gallery, public schematic count and primary download, submission and approval metadata, and the public history count. Missing historical approval dates are null. An unpublished primary schematic contributes neither metadata nor a download link.
8. **Public history.** `GET /v1/builds/{id}/history` pages published revisions newest first. Changes cover public dimensions, names, description, version specification, timings, orientation, and creator names. The first published revision has no public predecessor.
9. **Catalogue filters and sorts.** `GET /v1/builds` takes `category`, `version_id`, repeated `tag_id` and `tag_slug`, `account_id`, `creator_name_id`, `status` and `submitted_by=me`, which lists the caller's builds in every status unless `status` narrows it. Sorts are `id`, `newest`, `oldest`, `updated`, `fastest_open`, `smallest_volume` and `title`. Text search is `/v1/search`, where the same filters are query clauses (`tag:`, `creator:`, `version:`).
10. **Edit through drafts.** A web draft with `source_build_id` starts with the approved build's public editable answers and pins its build revision. Finalization applies authorized changes or returns a review vote ID. A stale revision returns 412 with field differences and preserves the draft. Moderators can read the full edit form at `GET /v1/builds/{id}/form`.

### Records

94. **Holder size and speed (P7).** Inclusive minimum and maximum filters cover width, height, depth, volume, opening and closing times, and extension and retraction times. One current holder must meet all supplied bounds.

Records, search and ranges share one **record holder summary**, `{build_id, title, creators: [{name, account_id | null}], preview}`, built from the holder's current public build summary; non-public holders are left out. **Metrics** everywhere are `{name: {value, unit, display}}`, with `display` rendered in the request locale. Record metrics are the first holder's; co-holders match it on the criterion.

11. **Record list filters and sorts.** `GET /v1/records` takes `build_kind`, `criterion`, `version`, `status` (`resolved`, or `unresolved` when the result has gaps) and repeated `tag_id` and `tag_slug`, which match a record's restrictions or the types in its category. The list holds current results only; search finds retired records with `record_state:retired`. Sorts are `id`, `recently_changed` (`computed_at`, which moves only when the published result changes) and `title`.
12. **Holders on record lists.** Each item carries `holders`, `metrics`, `category_id`, `status` and `holder_since`, the start of the open history period, which comes from completion dates. Door evidence is only on the detail.
13. **Richer detail history.** Each `PublicRecordDetail.history` period has holder summaries and `metrics`. Each publish rewrites history from current builds, so metrics are current values and chart 2 must not present them as past measurements.
14. **`PublicRecordDetail.siblings`** lists `{record_id, title, subtitle, criterion, version_scope, retired}` for the other records of the category.
15. **Range discovery and labels.** `GET /v1/records/ranges/door?orientation&height&depth` pages registered queries newest first with `published_at`. Registrations, publications and live results carry `labels: {types: [{id, name, slug}], restrictions: [{id, name, slug, operator, value}], version}`; `operator` and `value` are null for plain restrictions. Publications and live results carry `holders` for every build that holds a region, so the chart looks them up by ID.
16. **Door options come from the form option sources.** `GET /v1/submissions/form/options/{source}` is anonymous: `approved_patterns` for types, `approved_restrictions` and `approved_source_versions`; orientations come from the form manifest. P9 uses these, so no new endpoint is needed.
63. **Record categories (P7).** `GET /v1/records/categories` pages categories in one scope, each with its current records in criterion order. `GET /v1/records/series` pages series for one criterion. Both list available criteria, door types and opening suggestions in `choices`. Categories can omit choices with `include_choices=false`.
64. **Recent record changes (P1).** `GET /v1/records/changes` lists the latest ledger entries that added a holder, newest first, with the category listing's scope, kind, tag and door size filters. Each has a `kind` (`new`, `tied` or `broken`), new and previous holders, and both sides' first-holder metrics as published. Records published before the ledger existed start as `new` at their last change.
66. **Follow doors by size (P7).** Record filter follows take `door_sizes`, spelled as record categories name openings (`3x3`, `3x3x2`), and match a record's door opening when it is gained or retired. They combine only with the door kind, and the filter summary lists them.
88. **Records page filters (P7).** Categories and series take `pattern_slug` (any, all, or exact via `pattern_match`), `unrestricted`, and `creator_name_id` (any, all, or exact via `creator_match` on one current holder build). `tag_slug` matches showcase tags against the current holders' builds. `choices` lists every pattern, restriction, showcase tag and creator name the listing could be narrowed to.
67. **Link records to range queries (P7, P8).** Door categories on `records/categories` and door records on `records/{id}` carry `range_query_id`, the newest registered query whose widths include the opening, or null. A query matches when its orientation, types, restrictions, height and depth make the record's category at that width, and its version agrees: all-time records match queries over all versions, up-to-date records those that follow the current version or fix the record's version.
82. **Build browsing (P4).** One build listing takes every P4 filter as a parameter (kind, door opening, tags, opening time and width ranges, version, creator, words) and returns `choices` like item 63's: builds per kind, door opening, tag, version and creator, each ignoring its own filter, plus item 19's histograms. `/v1/search` already takes the ranges and returns histograms; `/v1/builds` already takes kind, tags, version and creator. Compile both from one core filter rather than growing two.

### Search

18. **Field reference.** Each `/v1/search/fields` entry has a `group` for laying out FieldFilters and P3, the canonical query `unit`, its `scopes`, `choices: [{value, scopes}] | null` for enumerated fields, `examples` (query strings P3 makes clickable) and `metric`, true for the measurements the P2 records table shows as columns. The response is the same in every language. The web labels built-in fields from the `search_field` and `search_field_description` vocabulary groups, and choices from the group the field's `vocabulary` names. Data-tag fields carry their tag's `label` instead. Result metrics carry their own formatted values (see Records), so there is no display unit.
19. **Search sort.** `sort` is a sortable field of the scope, `-` prefixed for descending (item 58). P2 offers the item 18 fields with `supports_sort`, named by their label and direction. The `search_sorts` suggestion source spells these out in the request language, the same way the bot does.

### Tags

21. **Public glossary (P11, P12).** Filter `GET /v1/tags` by kind, authority and name or alias prefix. Each entry includes aliases and counts of approved builds and current records. Detail includes the description, rules link and edit revision.
22. **Tag page builds.** `GET /v1/builds?tag_slug=` (items 9 and 59) avoids the waterfall of tag, then query name, then search on P12.
23. **Tag moderation (X3).** Users submit showcase tags to `POST /v1/tags/proposals`. Staff page the queue by status (pending, oldest first by default), approve or reject pending proposals, archive approved tags, and add aliases to official restrictions. Writes to existing tags take the revision the user reviewed.
65. **Tag descriptions in lists (P11).** Every `GET /v1/tags` entry carries the tag's `description`, so P11 can show it without loading each detail.
79. **Public proposer on tag proposals (X3).** Proposals carry `proposer: {account_id, display_name}` with the public account ID, like build submitters. It is null once the account is gone, and the name is null for a hidden profile.

### Creators and accounts

24. **Creator pages (P13).** `GET /v1/creator-aliases/lookup?name=` returns `{id, name}`. `GET /v1/creator-aliases/summary?name=` summarizes a credited name and `GET /v1/accounts/{account_id}/creator-stats` summarizes a public account across names. Both count distinct approved builds and distinct records held now or ever. The name summary also lists the visible `owners` with their name, avatar and build count, lists `unlinked_credits` nobody owns with their build, and, for a signed-in caller, `viewer.pending_credit_ids`.
25. **Creator builds (P13).** Filter `GET /v1/builds` by `account_id` or `creator_name_id`. Each build appears once. Each credit carries a stable `credit_id`, its printed name and a nullable public `account_id`.
26. **Credit claims (P17, A3, X4).** `POST /v1/creator-aliases/{id}/claims` claims every published credit under the name that the caller doesn't own, as the bot does. Applicants read `GET /v1/accounts/me/claims`. Staff read pending claims oldest first at `GET /v1/claims` and post decisions to `/v1/claims/{id}/approve` or `/reject`. Approval takes the selected `credit_ids` and requires `reassign: true` to replace an existing owner. Later builds under the same name are unaffected. Historical links migrate as automatic attributions, with conflicting credits left unassigned.
27. **Staff account picker (X5, X6).** `GET /v1/suggest/accounts?q=&limit=` suggests public account UUIDs by name, linked handle or exact ID for callers with `account.profile.moderate` or `perm.subject.inspect`.
28. **Account deletion (A2).** `GET /v1/accounts/me/export` downloads account records in JSON or zipped CSV. `DELETE /v1/accounts/me?credits=keep_name|remove` deletes the account and clears the session cookies. It returns 403 `RECENT_SIGN_IN_REQUIRED` when the browser sign-in is over ten minutes old, and 409 `ACCOUNT_DELETION_BLOCKED` with `pending_submissions` and `open_votes` counts while reviews are open. See [account deletion](../../account-deletion.md).
29. **Merge codes (A3).** Preview and completion accept lowercase, whitespace and hyphens in a merge code.
80. **Claim detail (X4).** The staff queue `GET /v1/claims` returns `CreditClaimReview`: the claim's name and date, the claimant as a public summary, all of the claimant's linked identities (provider, subject, display name, verification time) as evidence, and each claimed credit with its build's catalogue and author names and its current owner. Applicants' own claims keep the plain `CreditClaimDetail`.
83. **Past records (P13).** `CreatorStats` lists the records an account held but no longer holds, each with its catalogue name and the date it was lost, newest first, so P13 can open them instead of only counting them.
84. **Collaborators (P13).** `CreatorStats.collaborators` lists up to six other people credited, in any role, on the creator's approved builds, by shared builds then name. A person is their public account, else their alias, else their folded name, and shows the name printed on their newest shared build. `account_id` is null for unlinked names and hidden profiles.
85. **New credits under your names (A3).** Credits are owned one by one, so a build credited to a name after its claim is unowned. List the caller's unowned credits under names they already own credits under, so Credits can offer to claim them in one step.
86. **Claim notes (P17, X4).** A claim takes an optional note for the moderator, such as a link proving the builds are the claimant's, and the review queue shows it. Needs a column on `alias_claims`.
87. **One credit for a person and a name (P17).** `builds?account_id=&creator_name_id=` matches both on the same credit, so P17's owner filter leaves out builds crediting the owner under another name and someone else under this one.
101. **Unattributed credits under a name (P17).** `builds?creator_name_id=&unattributed=true` lists builds whose credit under the name no public profile owns, counting hidden profiles' credits as unattributed. The name summary counts those builds in `unattributed_builds`.

### Notifications

29. **Typed payloads.** `InboxNotificationDetail.payload` is a union discriminated by `kind`. Build kinds carry `build: {id, title}`, record kinds carry `records: [{id, title}]`, and the item has an `href`. Builds link to `/builds/{id}` even while pending or rejected, so those links need item 8.
30. **Inbox list improvements.** The inbox page carries `unread_count`, `unread_only=true` filters it, and `POST /v1/accounts/me/notifications/inbox/read-all` marks everything read as one undoable edit. Its optional `through_id` leaves items that arrived after the page loaded unread.
31. **Readable subscriptions.** `NotificationSubscriptionDetail` carries `subject_label`, `subject_href`, and a localized `filter_summary`. Creator follows link to `/accounts/{id}`, so a follow covers that account across credited names. `GET …/subscriptions?kind&subject_id` answers toggle state for pages without a `viewer` block.

### Submissions

78. **Correction evidence (M3).** Proposals include the source message content and link when known, and visible linked build summaries for the match picker.
95. **Public edit form (S2).** The edit draft’s pinned form endpoint returns the public fields it accepts.
96. **Resume an edit draft (M4).** Creating a draft for a source build returns the owner’s existing open edit when available.
97. **Draft limit (S1).** The draft list includes the account’s limit and `can_create`.
81. **Edit attachments (S2).** Edit drafts stage media and schematics through the usual upload routes. Finalization accepts published attachment IDs to remove and the distribution grant for newly added schematics. Changes publish directly or go through the build’s edit vote.

36. **Finalization status.** S2 polls active attempts with `If-None-Match`, backs off while unchanged and pauses in hidden tabs. Use the status read-duration histogram (count and latency by conditional response) and completion-observation latency to decide whether push is warranted.
37. **Draft sharing.** `GET/POST /v1/submissions/drafts/{id}/editors` and `DELETE …/editors/{account_id}` let the owner invite and remove editors by public account ID. Drafts and draft lists carry the viewer's `role`; S2 still needs an editors panel.
38. **Record preview.** Saved drafts and reviewed submissions expose `/record-preview` under their own detail routes; the draft editor and the review page show it as a "Records" section. A review-session link selects its archived revision. Both compare against current approved builds with publication rules and return missing facts and deltas against current holders.

**Creator credit picker.** The `creators` suggestion source returns names printed on approved builds, including names credited to hidden accounts. The separate `creator_profiles` source returns visible accounts. A submitter can credit “RedFox” and explicitly nominate Alice via `proposed_account_id`. A name match alone assigns no account. Reviewers can change or clear the nomination before approving the build.

32. **Draft progress.** Drafts and draft summaries carry `progress: {sections: [{section_id, required, filled}], missing: [field_id]}`. The server counts the visible required answers the way finalization checks them. Progress is null if the server no longer serves the draft's form revision. Summaries also carry `source_build_id` and `issue_count`. Submitted drafts leave the list, and A5 reads `builds?submitted_by=me`, so summaries have no `build_id`.
33. **Live validation.** Changes reject out-of-bounds values with 422 field errors carrying `params` (item 50). The manifest's `constraints` let S2 check bounds as the user types, and `progress.missing` lists unanswered required fields before finalizing. Drafts never store invalid answers: S2 keeps an out-of-bounds value in the form, shows the field error, and skips autosave until the value is valid.
34. **Field units.** Dimension fields have `unit: blocks`, and duration fields have `unit: game_ticks`. Layout (width, placeholders) stays with the client. Labels and help text are localized to the request locale. Add section descriptions once there's copy for them.
35. **Media previews.** Each artifact in a draft media response has a root-relative `url` for `GET /v1/submissions/drafts/{id}/media/{upload_id}/artifacts/{role}`. The route serves completed outputs and thumbnails to callers who can access the draft. Islands are same-origin with cookie auth (item 52), so no signed URLs.
36. **Correction proposals list.** `GET /v1/submissions/revisions` lists proposals for staff, filtered by `status` (`pending`, `applied`, `expired`) and `build_id`, sorted by `id` or `oldest`. Pending includes proposals that don't have a matched build yet. `before` and `after` are keyed by a fixed set of build attributes, not form fields, so M3 labels them itself. Needed by M1 and M3.

73. **Inferred draft provenance.** Draft responses carry `inferred`, the `source_messages` the bot read (content, time and jump link as captured), and `unresolved_fields`: fields whose inferred value did not fit the form and were left empty. The post's attachments and their missing, registered or discarded state come from `GET …/drafts/{id}/supplied-files`. Needed by S2.
74. **Edit draft base and rebase.** Edit drafts return `source_answers`, the public answers at `source_revision`, so S2 diffs `answers` against them. After a 412, `POST …/drafts/{id}/rebase` with `base_revision` moves the draft onto the build's latest revision: changes to fields nobody else edited are kept, and fields both sides changed take the latest value. Needed by S2.
75. **Reviewed revision on submissions.** `GET /v1/submissions/{id}` returns `build`, a `BuildDetail` of the reviewed revision, while that is still the build's current revision; it is null once a decision or a newer edit moves the build on, and S3 falls back to `reviewed_facts`. Retained media and schematic downloads of a build under review are served to whoever can see the build (its submitter and reviewers) with `no-store` caching. Needed by S3.
76. **Withdraw a submission.** `POST /v1/submissions/{id}/withdrawal` lets the submitter cancel a pending submission and returns the updated `SubmissionDetail`; anything no longer pending is a 409. An edit's review vote closes without a decision. A new build's vote closes the same way and the build becomes rejected, so it leaves pending lists, but nobody gets a rejection notice. Discord cards refresh through the usual sync queue. Needed by S3.

### Voting and review

98. **Review age (M1).** Review votes include the session’s `created_at`.
99. **Build names (M1).** Corrections and version-result items include a visible build summary.
100. **Queue totals (M1).** Grouped reports and pending version results return the standard page envelope, counting decisions before pagination.

39. **Review queue.** `GET /v1/vote-sessions` pages build submission and edit votes for callers who can see pending builds. Repeated `kind` matches any selected kind. `status` narrows the queue, and `sort` is `id`, `newest` or `oldest`, so `status=open&sort=oldest` is the queue. Each item is a `VoteSessionDetail` with the caller's `own_selection`, plus the build summary and `submitted_by`. Tab badges come from each list's `total` (correction proposals are item 37). Build votes have no deadline. Needed by M1.
40. **Web voting.** `POST /v1/vote-sessions/{id}/votes` takes only an `option_id`, and `DELETE` takes nothing. Build reviews and network polls accept web ballots; log deletion votes and server polls are voted on their Discord cards only and refuse web ballots. A build review ballot is weighed from the voter's stored roles in the network's owner guild, a network poll ballot weighs 1, and each keeps its weight. `VoteSessionDetail.viewer` is `{eligible, weight}` for signed-in callers while the session is open, and each option carries its `multiplier`. See [the voting redesign](../completed/voting-redesign.md). Needed by M2.
41. **Visible poll voters.** `VoteSessionDetail.voters` lists `{display_name, option_id}` for `visible_live` polls, the only kind that shows ballots in Discord, and is null otherwise. Anonymous readers see it too. A hidden profile shows a null name. Build reviews need nothing more: M2 already loads the build, and polls carry `poll.deadline`.

77. **Review queue filter.** `GET /v1/vote-sessions?not_voted_by_me=true` hides sessions where the caller's account has a ballot. `GET /v1/submissions/review-queue` is gone; the session's `review_queue` count still counts pending submissions. Needed by M1.

### Schematics and media

42. **Schematic summary and videos.** `SchematicSummary` has `attached_at` and `blocks: {top: [{block, count}], other}`, with the ten most common blocks by name; the slices sum to `block_count` (chart 3). `blocks` is null for files analyzed before counts were stored. Filenames stay private, as they can name players. There's no per-schematic `render`: only the primary attachment gets a preview, and build detail already lists it in `media` as `kind: "render"`. `GET /v1/accounts/me/schematic-videos?schematic_id=` pages the caller's own videos.

### Admin

43. **Runtime settings metadata and Discord names.** Needed by X1, where raw snowflake inputs are unusable.
    - `RuntimeSettings` fields are annotated with a `SettingGroup` and, for Discord IDs, a `DiscordKind`. Both reach every settings property in OpenAPI as `x-squid-group` and `x-squid-discord-kind`. The web localizes labels and descriptions by field name.
    - `GET /v1/settings/runtime` returns each Discord ID as `{id, name}`. `name` is null when Discord no longer knows the ID or the bot cannot see it, and `names_resolved` is false when Discord was unavailable.
    - `PATCH` rejects a newly set ID of the wrong kind with a `discord_channel`, `discord_role` or `discord_user` rule issue (item 50), whose reason is `unknown` or `category`. Roles must belong to the owner guild; channels may be in any guild the bot sees, since build logs are read from partner servers. While Discord is unavailable, IDs are stored unchecked.
    - The owner guild is `BotIdentityConfig.owner_server_id`. `GET /v1/settings/runtime/channels` and `/roles` list its channels and roles for pickers.
44. **Diagnostics.** Needed by X2.
    - The list filters by `surface`, `error_code`, `work_lost` and an `occurred_after`/`occurred_before` range (a time without an offset is UTC). Anchors already seek on `(occurred_at, id)`.
    - `GET /v1/diagnostics/errors/stats` returns `{retention_hours, days: [{day, surface, count}]}` for chart 7, counting unexpired reports per UTC day. Retention is configurable, so the chart takes its window from `retention_hours`.
    - No per-report delete. Reports expire anyway, and deleting one just destroys evidence.
45. **Permissions.** Routes over `PermissionAdministrationService`, whose authority and rank checks decide every write. Needed by X6.
    - Subjects are accounts, by public ID, or Discord roles with their guild. Stored rows are addressed by ID: `GET`, `POST /v1/permissions/grants` and `DELETE /grants/{id}`, the same for `/assignments`, and `/roles` with `PATCH` for rank, `POST`/`DELETE /roles/{id}/patterns` and `/roles/{id}/includes`. Grants are granted and revoked, never edited.
    - `GET /v1/permissions/nodes` lists the catalogue by domain. `GET /explain` returns each node's decision with its rule trace (origin, source and the role it came through). An account explained with `guild_id` counts its member roles there, which needs Discord; callers without global authority see only guild-scoped nodes, as `/access` shows them.
    - `GET /v1/permissions/audit` pages by cursor (item 55).
    - The website acts without a guild, so only global administrators can change permissions there; server admins keep using `/access`. Acting for a guild would need the caller's own membership resolved per request.
46. **Record operations.** `POST /v1/records/{id}/recompute`, `GET /v1/records/{id}/inspection`, `POST /v1/records/recomputes`, `GET /v1/records/recompute-queue` and `GET /v1/records/drift`; see [Admin operations](../../record-computation.md#admin-operations). Needed by X7.
47. **Version corrections.** `POST /v1/versions` adds a release the announcement channel missed. `PATCH /v1/versions/{id}` corrects edition, release numbers or `data_version` in place, so builds and records that use the entry follow it; the change is recorded as a build edit of every build that uses it. `DELETE` only removes an entry nothing refers to and answers 409 `VERSION_IN_USE` otherwise. Needed by X8.

### Home and servers

48. **Home data.** P1 makes parallel calls: `records?sort=recently_changed&page_size=6`, `builds?sort=newest&page_size=6`, and `GET /v1/stats` for `{builds, records, creators}`. `builds` and `records` match the default lists' totals. `creators` counts the creators and designers on approved builds, deduplicated by public account where available, otherwise by credited name ID, provider subject or lowercased name, in that order. A per-month record chart can come later, since P1 doesn't show one.
49. **Server directory.** `GET /v1/minecraft/servers` pages Paper servers with a public profile, oldest first, for the plugin section of `/about` (P14). Turning on the public profile is the opt-in to being listed. `sponsor_opt_in` only credits the server on builds submitted from it, and it shows here as `sponsor`.

### Cross-cutting

50. **ProblemDetail field errors.** Validation failures include `context.fields: [{field, code, params}]`. Core reports domain field IDs, including fields on saved drafts. Request decoding reports JSON Pointers rooted at the request location. Request-wide failures have an empty list. Use the SDK’s `ValidationIssue` union and `FieldErrorCode` for exhaustive formatters. Multiple issues can target one control.
51. **Editor revisions.** Build forms, draft creation and manifest upgrades return the ETag for the revision in the body. Profiles and linked identities share the account ETag. Send the tag unchanged on conditional writes. Draft changes use the draft’s numeric `base_revision`.
52. **Cookie and origin strategy.** Decided: islands call the API on the site's own origin, where the gateway already routes `/v1`, and take the CSRF token from `GET /v1/auth/csrf`. No Astro proxy. See "Same-origin API" in [README.md](README.md). No API change needed.
53. **A stable revision-conflict code.** Every stale-revision failure answers 412 with code `REVISION_CONFLICT`. This covers a stale `If-Match` or `base_revision`, a draft or build whose row moved under a change, and a lost commit race. Public context carries `expected` and `current` when the server knows them, plus `build_id` for builds and `changes` for a stale build edit draft. An `If-Match` tag for another item is a malformed request: it answers 412 `DOMAIN_ERROR`.
54. **Resource addresses.** A resource lives at `/{collection}/{id}`, keyed by an ID that never changes. Names are found by lookup, never used as path keys.
    - **Lookups** are `GET /{collection}/lookup?{key}=`, returning one resource or 404 with the same body as the ID route. Query parameters carry any text, whereas creator names in a path would need percent-encoding, and `%2F` is decoded inconsistently by proxies. Tags and credited names have one.
    - **Stored links use IDs.** Notification hrefs, follows and payloads never embed a name. The website may keep readable routes such as `/credits/{name}` and `/tags/{slug}` that resolve through a lookup.
    - **Filters** follow item 58: `tag_id` and `tag_slug`, never one parameter that guesses, and `account_id` for accounts.
    - **Values defined in code** (`/auth/{provider}`, `/suggest/{source}`, `/media/{kind}`) and opaque references (`/diagnostics/errors/{reference}`, `/schematic-renders/{recipe_hash}`) may be path segments.
    - **Accounts** are one collection keyed by the public UUID, which survives merges; the integer ID never appears in the API. `/accounts/me` is the caller's private view and holds its self-only routes (Discord build indexing, identities, merges, notifications); `/accounts/{id}` is the public profile. Routes that owners and staff share, such as `/accounts/{id}/profile` and `/minecraft/refresh`, take an ID or `me`, and core decides which permission applies.
    - **Credited names** are searchable spellings at `/creator-aliases/{id}`. Each individual build credit can link to one public account. A spelling can appear on credits belonging to different people.
