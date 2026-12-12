# Screens

Every screen the site needs to expose squid/core. IDs (P public, A account, S submission, L link flows, M moderation, X admin) are referenced from [components.md](components.md) and [api-gaps.md](api-gaps.md).

Rules that apply to every screen:

- Reading, links, pagination and filtered URLs work from the server-rendered HTML; richer interactions, including filter controls, may need JavaScript ([web/AGENTS.md](../../../web/AGENTS.md#javascript)).
- Listing state lives in the URL.
- Actions that need a signed-in user link to sign-in when the visitor is anonymous.
- Staff-only actions are never shown to people who cannot perform them.
- A screen is designed for what users need. When the API lacks something, the screen cites an api-gaps item instead of dropping the need.

Each screen lists only the fields that say something: *Goal*, *Layout* (reading order, wide and phone), *Needs*, *States*, *Actions*, *Data* (endpoints or api-gaps items).

## Public catalogue

**P1. Home `/`**
- *Goal:* see what Squid is and what just happened, then reach a build or record in one click.
- *Layout:*
  1. Hero: one sentence on what Squid is, a large `SearchBox` (the header search is hidden here), example queries as chips that open P2, and the counts as one line ("1,204 builds · 380 records · 260 creators"). A "Submit a build" link sits beside the box.
  2. "Latest record changes": the newest as a `FeaturedBuild`, then four rows and a link to P7. Each row says what happened: broken (new holder over previous holder), tied, or new record, with the deciding number and relative time. This is the site's only before-and-after view; P7 sorts by recent change instead.
  3. "New builds": six `BuildCard`s (three columns wide, one on phones) and a link to P4.
  4. Record kinds (door, entrance, extender, utility), each linking to its P7 tab.
- Header and footer already carry sign-in, Submit and Discord. The range explorer is reached from P7 and P8.
- *States:* an empty catalogue hides sections 2 and 3. A failed call breaks only its section.
- *Data:* items 48, 64.

**P2. Search `/search?q=&scope=&sort=&view=&offset=`**
- *Goal:* answer a precise question, such as "flush 3x3 doors under 10 ticks", across builds and records.
- *Layout:* title with a help link; the query box across the full width; filter chips; tabs (All, Builds, Records) with counts. P4 offers most of the Builds tab as controls. In the builds and records scopes a `FilterPanel` sits left of the results and collapses on phones into a "Filters (n)" sheet. The results column holds `ResultsToolbar`, results and `Pagination`. The all scope has no panel.
- *Needs:*
  - Autocomplete while typing (JS). A rejected query shows its message under the box, marked at `context.position`, with each suggestion as a link that applies it.
  - Chips come from `filters`; each links to its `without` query.
  - The all scope groups by build (`group_by_build`): a build and its matching records are one card ("Holds 3 matching records"). Tag and creator hits are a "Did you mean" row linking to their tag page (P12, P20 or P21) and the creator's page, not a tab: they are lookups, not results.
  - A curated panel, not one control per field; rare fields are what the query language is for. Records: kind, criterion, version scope (all-time default), restrictions and types, door size. Controls write query clauses.
  - Sort: relevance when the query has free text, otherwise newest, plus the scope's sortable fields.
  - Records: a table with `metric` columns and the title pinned. No column hiding.
  - Build and tag hits highlight matched text. "Download results" (CSV, JSON) in the toolbar.
- *States:* a blank query in the all scope shows example queries and a link to P3; in the records scope it lists everything. A tab whose count is null shows no count. No results: echo the query, and offer removing the last chip, the all scope, and P3.
- *Data:* `/v1/search` (`counts`, `distributions`), `/fields`, `/suggest`, `/export`; `/v1/tags?kind=` for tag pickers; item 61 for tag hits.

**P3. Search help `/search/help`**
- *Goal:* write a first query, then look up a field.
- *Needs:*
  - Recipes first: about eight common questions as runnable queries. Most people edit an example instead of reading grammar.
  - Syntax: words and `"phrases"`, `field:value`, `<`/`>=` comparisons, `[3 TO 5]` ranges, comma alternatives, `AND`/`OR`/`NOT`, parentheses, and units (`gt`, `s`, blocks).
  - Field reference by `group`: label, aliases, type and unit, scopes, sortable, and examples as links. Tag-backed fields link to their tag page instead of repeating the definition.
- *Data:* item 18.

**P4. Builds `/builds?q=&kind=&opening=&tag=&min_time=&max_time=&min_build_width=&max_build_width=&version=&creator=&sort=&page=`**
- *Goal:* find builds without learning the query language. P4 covers most of what P2's Builds tab can ask; P2's search bar is a quicker way to ask it.
- *Layout:* kind tabs as on P7, then P7's row of filter pills, `ResultsToolbar` with the count and sort, `BuildCard`s and numbered `Pagination`. The header's Builds link goes here.
- *Needs:*
  - Filters, each a pill with its value: words, opening (doors, P7's opening row), tags (restrictions and types are tags), opening time and build width as ranges over a histogram (chart 6), version, and creator. Tag choices show availability under the other filters (item 102).
  - Sorts: newest (default), fastest opening, smallest volume, recently updated, and relevance while words are entered.
  - A card names its record when the build holds one; most builds don't.
  - Only the unfiltered first page is indexed.
- *States:* a page past the end links to the last page, as P7 does. No results offer removing the last filter or clearing them all.
- *Actions:* "Search these", which opens P2 with the filters as query clauses.
- *Data:* `GET /v1/builds` for kind, door size, tags and sort; the other filters render disabled until item 82.

**P5. Build detail `/builds/[id]`**
- *Goal:* decide whether this build is worth using, then get it.
- *Layout:*
  1. Header: title and subtitle, creators, category, a "Holds N records" badge that jumps to the records, and the edit button.
  2. Wide screens: media on the left; on the right, headline numbers, the download, and current records. Phones stack them in that order, so the download stays near the top.
  3. Full width below: description, specifications, the "More" disclosures, and a footer line.
- *Needs:*
  - Media: the render, images, and the 3D viewer when a primary schematic is published. External videos are thumbnail links.
  - Headline numbers: opening and closing times (and visible times for doors), extension and retraction for extenders, size, and volume.
  - Download: the primary schematic's format, file size and license. Other schematics and world downloads are listed under it.
  - Records: current records with their deciding number. A record held in both version scopes appears once. Former records go under a "Previously held (N)" disclosure.
  - Specifications: versions as written (no "up to date" badge, since version data is too sparse), orientation, tags linking to their pages (P12, P20 or P21), and credits other than creators.
  - "More" disclosures: the door expansion for expandable doors, and block composition (chart 3).
  - Footer line: submitted, approved, and "last edited *date* by *name*", which links to P6. A sponsor shows here as "Submitted from *server*" with a copyable address.
- *States:*
  - Pending or rejected: `builds/{id}` answers 404. For a signed-in viewer the page tries `submissions/{id}` and redirects to S3 if that succeeds; otherwise it is a 404. Notification links keep working and pending builds stay hidden.
  - No media: the facts span the width.
- *Actions:* download (primary), favourite, share (copies the link; one action, not two). "Add to collection…" sits beside them (see A11). Edit and "Suggest a correction" are one button labelled by `viewer.edit_mode` that posts to M4; it is primary for owners and staff. Anonymous visitors get "Suggest a correction", which links to sign-in.
- Following lives on P13 and voting on S3. Previews render automatically; video generation stays off the web for now.
- *Data:* `builds/{id}` (items 7, 59), `builds/{id}/schematics` (item 42).

**P6. Build history `/builds/[id]/history`**
- *Goal:* find out who changed what, and when.
- *Layout:* a back link to P5, then revisions newest first. Each shows the actor, time and kind, then each changed field as label, before and after. Long values collapse into a disclosure.
- P5 links it from the "last edited" line.
- *States:* the first revision reads "Published" with no diff. Hidden actors show as "a member", and system edits name the system.
- *Data:* `builds/{id}/history` (item 8).

**P7. Records `/records?kind=&scope=&criterion=&opening=&tag=&sort=&page=`**
- *Goal:* see who holds what in a family of builds, such as 3x3 doors. Precise questions belong to P2.
- *Layout:*
  1. Kind tabs: All, then each build kind, doors by default. All lists every kind's categories in the grid only, without the door filters; a kind's rows leave the criteria it lacks empty.
  2. The version scope, then the opening expression and size suggestions for doors. Then one filter pill per question: door type, pattern (any or all), restrictions (any, unrestricted only, or required ones), the current holder's creator, and showcase tags. Each opens a panel listing every option with a local search, and changes apply at once. A pill with nothing to offer and no value is hidden. The choices are slow, so the bar fetches them after the results render; until then each pill that could apply shows its value from the URL.
  3. A grid with one row per category and one column per criterion the listing could show (its `criteria`), so columns don't shift between pages. On phones each category becomes a card with its criteria stacked.
  4. The number of matching categories or series and pagination.
- *Needs:*
  - A cell shows the deciding number, linking to P8, and the holder's creators beside a thumbnail linking to the build. Build titles don't fit and mostly repeat the category. Co-holders stack under the holder, one per line. Unresolved records get a quiet marker with an explanation; status filtering belongs to X7.
  - Door rows link to P9 ("All widths") when a range query exists.
  - Sorts: catalogue order, which follows the rules, and recently changed.
- Retired records stay in P2.
- *Actions:* follow these filters (signed in), and "Search these", which opens P2.
- *Data:* `records/categories` or `records/series`, and `records/choices` from the filter bar; items 66 (follow by door size) and 67 (range query link).

**P8. Record detail `/records/[id]-[slug]`**
- *Goal:* find out who holds this record, with what number and since when, and whether that could change.
- *Layout:*
  1. Header: title and subtitle, kind, version scope, and a quiet freshness line.
  2. Sibling tabs: one per criterion, each followed by its up-to-date variant.
  3. The holder: one featured card with large numbers and "since *date*". Co-holders form a grid with a sentence saying why they share the record (identical completion dates, or none supplied).
  4. Below: tied builds (same numbers, completed later), "Could change" (contenders with their missing facts named), then history.
- *Needs:*
  - History: a timeline of holder periods. For fastest and smallest criteria with three or more periods, a step chart (chart 2) sits above the timeline, captioned that values are each holder's current measurement (item 13).
  - Door evidence: a "How this was evaluated" disclosure, shown only when an expandable door's configuration decided the result.
  - Door records link to P9 when a matching range query exists.
- *States:*
  - Unresolved: a notice says N builds could take the record and links to the contenders.
  - Retired: no holder card; the header says who held it last and until when.
  - Hidden holder: an empty state.
  - Stale slug: redirect to the current one.
- *Actions:* follow (primary, signed in), share. Staff: inspect the computation and recompute (item 46).
- *Data:* `records/{id}` (items 12–14, 59), item 67.

**P9. Door range explorer `/records/ranges`, `/records/ranges/[queryId]?width=`**
- *Goal:* for a door category with fixed height and depth, find the smallest build at a given width, or at every width.
- Separate from P8 because a record covers one opening size, while a range also covers widths that have no record.
- *Layout of `/records/ranges`:* a category form (orientation, types and restrictions by name, height, depth, version) above the registered queries that match it. Submitting opens the matching query. If none matches, signed-in users get a live lookup, marked "Live, not published", which staff can register; anonymous visitors see "Not published yet" and a sign-in link. The lookup can time out, and crawlers must not trigger it.
- *Layout of `/records/ranges/[queryId]`:*
  1. Header: labels, version, analysis status and freshness.
  2. A width box.
  3. A table of regions, each with its widths in words ("odd widths from 5") and the holder. The selected width's row expands to the holder's configuration, with build and branch.
  4. A band chart (chart 1), beside the table on wide screens and below it on phones. Regions carry no size, so it shows who holds which widths, not a size curve. Above about 20 regions the chart moves into a disclosure.
- *States:* an analysis that is not exact shows its status and diagnostic with no regions. Unresolved or candidate-less regions say so in words. A width outside the bounds says so.
- *Actions:* look up a width, open a holder, share. Staff can refresh or register.
- *Data:* item 15, `records/ranges/door/{id}`, `…/at/{width}`, `records/lookup`, option sources (item 16).

Patterns and restrictions mean different things, so each has its own pages. A pattern is what a door looks like, so its pages lead with pictures. A restriction is a rule, usually one tier of a family, so its pages lead with definitions and tiers. The header's "Rules" link opens Patterns, and tabs move between Patterns, Restrictions and community tags. The door rules are a Google Doc whose headings can't be linked, so every rules link opens its top. Linking title words to these pages is deferred.

**P11. Patterns `/patterns?q=`**
- *Goal:* recognise a pattern by sight and find its name.
- *Layout:* filter box, then one section per rules group in rules order (door block arrangement, door block composition, hallway arrangement, hallway composition), each a grid of cards. Then modifiers and entrance patterns.
- *Needs:*
  - A card shows the closed and open pictures side by side, the name and the build count. Without an illustration it shows the example build's preview, captioned "Example: *build*". With neither, a name-only placeholder in the same frame keeps the grid even.
  - Modifiers (Vertical, Reversed, Inverted, Dual, Slab-Shifted) are plain rows saying what they change, since a picture of one alone means nothing.
  - The filter submits `q`, matching names and aliases, and hides the sections it empties.
- *Data:* `tags?kind=pattern&sort=rules` (items 107, 109, 110).

**P12. Pattern `/patterns/[slug]`**
- *Goal:* see what one pattern looks like and find builds that use it.
- *Layout:* breadcrumbs to its group, the name and aliases, `RelatedLinks` for builds and records, then the closed and open pictures large, the definition with the door rules link, then previews side by side when wide: the six newest builds and up to ten records.
- *States:* without an illustration, the example build stands in, captioned and linked; with neither, the definition leads. A stale slug or another kind's slug redirects.
- *Actions:* search builds with this pattern (primary), follow new records with it, Add to collection.
- *Data:* `tags/lookup`, `builds?tag_slug=`, `records?tag_slug=` (items 22, 108, 110, 111).

**P19. Restrictions `/restrictions?q=`**
- *Goal:* look up what a restriction requires and how its tiers differ.
- *Layout:* filter box, then one section per restriction type in rules order (wiring placement, animated, component, miscellaneous), each opening with one line on what the type limits. Rows follow.
- *Needs:* a row is a family: its name, its tiers strongest first as links ("Super › Full › Semi › Quart"), and the first line of its definition. A restriction outside any family is a row of its own. Rows say which build kinds they cover when not doors alone. The filter matches tier names and aliases and keeps the whole family row.
- *Data:* `tags?kind=restriction&sort=rules` (items 107–109, 112).

**P20. Restriction `/restrictions/[slug]`**
- *Goal:* understand one tier by comparing it with the rest of its family, and find where it is used.
- Titles and chips link to a tier, so each tier has a page, laid out as its family.
- *Layout:* breadcrumbs to its type and family, the tier's name, the ladder with this tier marked, and one line naming what it also counts as ("Full Seamless doors also count as Semi and Quart Seamless"). Then the family's introduction and every tier with its own definition, strongest first, this one marked; then `RelatedLinks` and the same previews as P12.
- *States:* a restriction outside any family shows its own definition, with no ladder. Counts include stronger tiers, matching the lists they open.
- *Actions:* as on P12. Staff: add an alias (item 23).
- *Data:* `tags/lookup`, `tags?kind=restriction` for the whole family, `builds?tag_slug=`, `records?tag_slug=` (items 22, 108, 111, 112).

**P21. Tags `/tags?q=`**
- *Goal:* find any tag by name, and browse community tags.
- *Layout:* a filter box searching every kind, links to P11 and P19, then community tags as an alphabetical list, marked as proposed by members, with build counts and descriptions when written. While filtering, matches are grouped by kind and link to their pages.
- A community tag's row links to its builds: it decides no record, so it has no page. `/tags/[slug]` redirects to P12 or P20, or to P21 filtered to a community tag.
- *Data:* `tags?authority=user` (items 21, 65).

Creator pages are about people: `/creators/[id]` takes a public account ID. A name printed on builds is not a person, since nobody may own it yet or several people may share it, so it has its own page at `/credits/[name]`. "Account" appears only in sign-in and settings.

**P13. Creator `/creators/[id]?view=&page=`**
- *Goal:* see what a person has built and what records they hold, and follow them.
- *Layout:*
  1. Identity: the avatar, name, pronouns and "Joined *month year*", actions at the right, then `RelatedLinks` for builds, records held and past records, which jump to the sections below.
  2. A sidebar beside the lists on wide screens, right after the identity on phones:
     - About: bio, links, linked Discord and Minecraft names, and "Also credited as" names that differ from the display name, each linking to its P17. Left out when empty.
     - Activity: first build, busiest year and records ever held, the facts the counts don't give.
     - Frequent collaborators: up to six creators credited on the same builds, with the shared build count (item 84).
     - Collections: the person's public collections (P18) with their entry counts, six at most, then "All *N* collections" expanding in place.
  3. Records held as compact cards (the record's two-line name), six at most, the rest behind a "Show N more" disclosure. A line under them counts records held in the past.
  4. Builds, newest first: on the first unfiltered page a builds-per-year chart (chart 5) with quiet years as zeros, then cards with a table toggle (`view=table`) and numbered pages.
- *States:* a hidden profile exposes only its ID, so the page says the profile is hidden and shows no counts or builds; credits keep the printed name. A merged account redirects to the account it merged into. Hidden profiles and any query are `noindex`.
- *Actions:* follow or unfollow (primary; anonymous visitors get a sign-in link), or "Edit profile" for the owner, linking to A2. Staff: "Clear profile" (X5). Each is a POST form to this page, so none needs JavaScript.
- *Data:* `accounts/{id}`, `accounts/{id}/creator-stats`, `builds?account_id=` (items 24, 25, 59), items 83 (past records) and 84 (collaborators).

**P17. Credited name `/credits/[name]?owner=&view=&page=&claim=`**
- *Goal:* see which builds carry a name and whose they are, and ask for credit if some are yours.
- A name is a label, not a person: each credit under it is owned on its own, so a name may belong to nobody, to one creator, or to several. The page looks the same whoever owns the credits. Another spelling redirects to the credited one. Names are not followed.
- *Layout:*
  1. Header: the name, "Credited name", and "*N* builds credited as *name*". No avatar, pronouns or join date, which would make the name look like a profile.
  2. Records held under the name, as on P13, only when there are any. An unclaimed name's records have no other page.
  3. Builds, with the owners above them. With no visible owner, a line says none of the builds are linked to a public profile. When one owner has every credit, one line names them: "*Owner* is linked to every build credited as *name*". Otherwise a filter row: "All", one segment per visible owner with their build count, most builds first and none summarised, then "No public profile". An owner segment filters to that owner's credits under the name (`owner=` a public ID, or `none`) and, once selected, links to their P13. Cards with a table toggle and numbered pages follow.
  No activity, collaborators, counts strip or per-year chart: those describe a person, and the owner's P13 is one step away.
- *Hidden profiles:* their credits count under "No public profile", so no segment shows which builds one hidden person owns. They are not offered for claiming.
- *Actions:* "Ask to be credited" (primary while credits remain that nobody owns or the viewer has asked for; anonymous visitors go to sign-in and come back to the confirmation). It opens `claim=1`, which explains that a moderator decides which of the unlinked builds are the viewer's, and later builds under the name aren't included, with "Send request" and "Cancel". Afterwards the header says the request awaits review and links to Credits.
- *Data:* `creator-aliases/summary` (`owners`, `unlinked_credits`, `viewer.pending_credit_ids`), `builds?creator_name_id=` with `account_id=` or `unattributed=true` (items 87, 101), claims (items 24–26).

**P18. Collection `/collections/[id]?edit=`**
- *Goal:* read a list someone curated and open what is in it. For the owner, shape the list.
- A collection is an ordered, annotated list of builds, records, creators and tags. Favourites (A11) are the one-click "I like this", like a like on social media; collections are what people arrange, explain and share.
- *Layout:*
  1. Header: the title, "by *owner*" linking to P13, the entry count and "updated *date*". The owner also sees a visibility badge. A description follows when written.
  2. Entries in the owner's order, one column at reading width on every screen. The order is the point, so entries are never grouped or sorted by kind.
- *Needs:*
  - Each entry is its target's catalogue row, followed by the owner's note in full, line breaks kept.
  - Build: thumbnail, catalogue name, creators and headline number, as on P4's rows.
  - Record: the record's two-line name, deciding number, and its holder, one per line when shared (the `HOLDER_LIMIT` rule).
  - Creator: avatar and name. Tag: name and its definition's first line.
  - Builds are the common case, so only the other kinds carry a small kind label.
- *States:*
  - Empty: the owner sees how to add things (Add to collection on build, record, creator and tag pages) and a link to P4; others see "Nothing here yet".
  - A target that stopped being public: the owner sees "No longer available" with the note and Remove; others don't see the entry, and it leaves their count.
  - Private and not the owner: 404, as for a missing collection. Unlisted collections and edit mode are `noindex`.
  - A hidden owner profile shows no byline.
- *Actions:* "Edit" for the owner (primary) and "Copy link" for collections others can open. Delete, in edit mode, confirms by name and says the entries go with it while the builds stay.
- *Edit mode (`edit=1`, owner only):* the page keeps its reading layout and gains controls in place:
  - Title, description and visibility at the top, saved in place. Visibility is Private ("Only you"), Unlisted ("Anyone with the link") or Public ("Shown on your profile"). When the owner's profile is hidden, Public's hint says it is not listed anywhere.
  - Each entry gets a drag handle, a note field saved on blur, and Move up, Move down and Remove buttons, which keyboards use instead of dragging. Remove shows "Removed · Undo", which restores the entry and its note at its old place.
  - "Done" returns to the reading view. Without JavaScript each control is a POST form to this page.
  - A 412 (the list changed in another tab) reloads the list with a notice.
- *Data:* `collections/{id}`, its entry routes, items 103–106.

**P14. Content pages: `/about`, `/rules`, `/privacy`, `/terms`**
- `/about`: what Squid is, how records work, the four ways to submit (web, Discord bot, CLI, Minecraft plugin) and the community. The plugin part lists servers with a public profile (name, copyable address, description, website), only when any exist; S1's plugin hint links there (item 49). This replaces a sponsors page, which an unlaunched site would leave empty.
- `/rules`: `docs/door-rules.md`, cleaned of Google Docs artifacts, with a table of contents. Heading IDs are a contract, because tags store `rules_anchor` links into them.
- `/privacy` comes from the API in the request language; `/terms` is static prose still to be written.
- Every heading has an anchor link.

**P15. System pages: errors and `/offline`**
- One error page with copy per status (401, 403, 404, 429, 500, 503) and a link home.
- 404 adds a search box. 500 shows the API's error reference (`instance`) for bug reports. 503 shows `Retry-After` and no search, since search needs the API.
- `/offline` is precached and cannot call the API, so it offers only retry.

## Account (signed in)

Settings is a set of short pages under `/settings`; [settings.md](settings.md) owns their map, shell, and saving patterns. The specs below describe each page's content.

**A1. Sign in `/sign-in?redirect_to=&reauth=`**
- *Goal:* authenticate, then return to what the user was doing.
- *Needs:* one button per provider (Discord today), with the Terms and Privacy Policy links above it. OAuth callback errors (`cancelled`, `invalid_state`, `provider_unavailable`) show inline.
- *States:* signed-in visitors are redirected to `redirect_to`, except with `reauth=1`, which A3 and A9 send when an action needs a sign-in from the last ten minutes. That page says why it is asking.
- *Data:* items 60, 61.

**A2. Profile `/settings/profile`**
- *Goal:* control what the public creator page shows.
- *Needs:*
  - Display name, pronouns, and bio, each with its limit (64, 40, 500) and a count on the bio.
  - Up to 10 label/URL links. With JS, rows are added and removed in place; without it, the form always ends in one blank row.
  - An avatar picked from the linked identities.
  - "Hide my profile", explaining that credits keep the printed name but stop linking to the account.
  - A "View public page" link, then name claims and their status; claims are made on P17.
- *States:* a 412 (the profile changed in Discord meanwhile) reloads the current values with a notice.
- *Data:* `GET /v1/accounts/me`, `PATCH /v1/accounts/me/profile` with the account ETag, `GET /v1/accounts/me/claims` (items 26, 51).

**A3. Connections `/settings/connections`**
- *Goal:* manage which Discord and Minecraft accounts are this account.
- *Needs:*
  - Identities grouped by provider: avatar, name, linked date, and a "Show on profile" switch. Java rows add "Refresh name"; its result is renamed, alias kept, alias contested (sent to staff), or claim pending.
  - Under Discord, the build indexing switch.
  - "Link another Discord account" (OAuth).
  - "Link Minecraft Java": run `/link` on the community server, enter the code, check the player name and UUID, agree to what is stored, confirm (item 68).
  - Unlink, with a confirm. Bedrock identities are listed, but there is no web flow to link one.
- *States:*
  - The last Discord identity cannot be unlinked, because Discord is the only sign-in provider (item 69).
  - When an identity being linked already belongs to another account, the page offers to merge that account into this one. Linking proved control, the same proof as signing in, so there is no code to copy between sessions. The preview lists the names, identities and build count that move, and says the other profile is deleted. Confirming is typed and needs a recent sign-in (item 70). Merge codes remain for the bot and CLI.
- *Data:* `/v1/accounts/me/identities`, `POST /v1/auth/discord/link`, `POST /v1/accounts/{id}/minecraft/refresh`, `PUT /v1/accounts/me/discord-build-indexing`, items 68–70.

**A4. Sign-ins `/settings/security` and Apps and devices `/settings/apps`**
- *Goal:* see everything that can act as the user, and revoke any of it.
- *Needs:*
  - Sign-ins: "this browser", then the other browser sessions with sign-in time, last seen, and a browser summary. Sign out one, or all others (item 71).
  - Apps and devices: CLI devices: label, fingerprint, created, last used, revoke. An empty list shows the CLI's login command.
  - Minecraft grants: Paper server label or "Fabric mod", issued, expiry, revoke.
- *Data:* `GET/DELETE /v1/cli/auth/devices`, `GET/DELETE /v1/minecraft/auth/grants` (item 57), item 71.

**A5. My builds `/me/builds?tab=submitted|credited`**
- One page with two tabs, since an approved submission appears in both lists.
- *Submitted* (default): new builds and proposed edits by this user, any status, with a status filter. Rows show title, new build or "edit of *X*", submitted date, and status; rejected rows show the outcome. Rows open S3. A line above the list links to open drafts (S1).
- *Credited:* published builds that credit the account, including credits on hidden identities and builds other people submitted, with the user's roles. Rows open P5.
- *Data:* `GET /v1/submissions?status=`, `GET /v1/accounts/me/builds` (item 6).

**A6. Notifications `/notifications?unread=`**
- *Goal:* catch up on what happened.
- *Needs:*
  - All and Unread tabs with the unread count, which also badges the header bell.
  - Each item: a kind icon, a summary ("Your door *X* now holds 2 records"), time, and its link. Opening an item marks it read. Each item toggles read and unread; "Mark all read" leaves alone items that arrived after the page loaded.
  - A link to A7. If DMs are suspended, a notice links there too.
- *Empty state:* says what notifies the user automatically and how to follow creators, records and searches.
- *Data:* items 29, 30, 58.

**A7. Notification settings `/settings/notifications`**
- *Goal:* choose where notifications go and what the user follows.
- *Needs:*
  - The inbox is always on. One switch also sends notifications to Discord DMs.
  - What is sent without following anything: review outcomes, records the user's builds gain or lose, drafts shared with the user, and, for staff, new submissions.
  - Following, grouped as creators, records and record filters. Each shows its label linked to the subject, or the filter summary, and can be unfollowed with undo. Paginated.
- *States:* DMs suspended (the bot could not deliver): explain how to allow DMs from server members, then turn the switch back on, which clears the suspension.
- *Data:* `/v1/accounts/me/notifications/preferences` and `…/subscriptions` (item 31).

**A8. Servers `/settings/servers`**
- *Goal:* run the Squid plugin on a Paper server.
- *Needs:*
  - Each server: label, created and rotated dates, listing status. Edit its public profile (name, address, description, website, "List on the About page", "Credit this server on builds submitted from it"), rotate the secret, or revoke it.
  - "Add a server" asks for a label, then shows the secret once with a copyable config snippet. Without JS the POST response renders the secret instead of redirecting, so it never appears in a URL.
- *States:* rotating or revoking ends the old secret at once. Revoking also ends every grant issued through that server, and the confirm says so.
- *Data:* `/v1/minecraft/auth/paper/installations` (item 49).

**A9. Account `/settings/account`**
- *Goal:* a copy of the user's data, and deletion. The title convention is on Preferences (`/settings/preferences`).
- *Needs:*
  - Download my data as JSON or zipped CSV (plain links).
  - Delete account: what is erased and what stays, a choice to keep the user's credits as plain names or remove them, a suggestion to download first, and typed confirmation.
- *States:* deletion is blocked while submissions or votes the user opened are pending; show the counts with a link to A5. If the sign-in is too old, "Sign in again" (A1 `reauth`) returns here. After deletion the user lands on P1, signed out, with a notice.
- *Data:* item 28, `/v1/title-baseline`.

**A10. Collections `/me/collections`**
- *Goal:* find one's lists and start a new one.
- *Layout:* a header with "New collection" (primary), then cards: "Favourites" first with its count, linking to A11, then collections, most recently updated first. A card shows the title, entry count, visibility, "updated *date*" and up to four thumbnails from its first builds.
- *Actions:* "New collection" asks for a title and visibility (Private by default) and opens the new list in P18's edit mode. Without JavaScript it is a form on `/me/collections/new`.
- *Empty state:* says what collections are for and offers "New collection"; the Favourites card stays.
- The account menu links here after My builds.
- *Data:* `GET /v1/collections`, `GET /v1/accounts/me/favourites` for the count, item 103.

**A11. Favourites `/me/favourites?view=&cursor=`**
- *Goal:* get back to builds the user favourited.
- *Layout:* build cards, newest first, with a table toggle and previous and next pages.
- *Needs:* each card can be unfavourited in place, with "Removed · Undo".
- *Empty state:* "Favourite builds from their page to find them here", with a link to P4.
- *Data:* `GET/PUT/DELETE /v1/accounts/me/favourites`.

**Favouriting and adding to collections (P5, P8, P12, P13, P20)**
- P5 shows a "Favourite" star toggle beside the download that adds the build to A11 at once (optimistic). It is not called Save, which would blur it with adding to a collection. P5, P8, P12, P13 and P20 show an "Add to collection…" button.
- "Add to collection…" opens a picker listing the viewer's collections, each checked when it holds the item. Checking adds the item at the end and unchecking removes it, at once. A filter box appears past eight collections. "New collection" names a list inline and creates it with the item in it. Notes are written on P18.
- Without JavaScript, and for anonymous visitors after sign-in, both actions go to `/collections/add?build=|record=|creator=|tag=`, which shows the same checkboxes as one form.
- *Data:* item 105, `GET /v1/accounts/me/favourites/matching`.

## Device link flows

L1 and L2 share one approval component: enter a code (prefilled from `?code=`), preview, approve, done. They keep separate routes because the codes come from different systems.

**L1. CLI link `/cli/link?code=`**
- *Goal:* approve a CLI device the user started.
- *Needs:* a preview of the device label, fingerprint and expiry. The client chooses the label, so the page says to approve only if the user just ran the login command. The done step says to return to the terminal.
- *States:* unknown or expired code, too many attempts, already approved.
- *Data:* `GET/POST /v1/cli/auth/enrollments/approval`.

**L2. Minecraft link `/minecraft/link?code=`**
- *Goal:* let a Paper server or the Fabric mod act for the user's linked Java account.
- *Needs:* a preview of the player name and UUID, the origin, and the server label for Paper.
- *States:* the player is not linked to this account: explain, and link to A3. Approval cannot link the player itself, because the Fabric mod's UUID is not verified.
- *Data:* `POST /v1/minecraft/auth/challenges/approval`, item 72.

## Submissions

A submission has two addresses: `/drafts/[draftId]` while it can be edited, and `/submissions/[id]` from submission onwards. A submitted draft's URL redirects to the submission, or to the build for an edit that published directly. Finalization progress is a state of the draft page, not a route.

**S1. My builds `/me/builds?page=`**
- *Goal:* start a submission, resume one, and see every build of yours at any stage. The header's Submit button and the account menu both open it.
- *Layout:* "Needs your attention", then "Continue", then "Start a new submission" (category cards from the manifest, two columns on wide screens), then "In review", "Not accepted" (the newest rejections), and "Published" (builds you submitted or are credited on, with your roles or "Submitted by you", paged). A footer says that drafts from the CLI, the plugins and Discord build-log posts appear here too, and links to A5 and the plugin section of `/about`. With no drafts, only the cards show.
- *Needs:* each draft row shows title or "Untitled door", category, origin, "Edit of *Build*" or "Shared with you", required fields filled (`3 of 9`), issue count, last edited, and expiry within 24 h. Attention rows say what blocks them ("Opening time missing"); most are Discord posts that could not be submitted automatically.
- *States:* at the draft limit the cards are disabled and a notice says why (item 97). Anonymous visitors get cards that link to sign-in.
- *Actions:* start (each card is a POST form that creates the draft and redirects), resume, discard (owner only, with a confirm).
- *Data:* `GET`/`POST /v1/submissions/drafts` (items 32, 37), `form/current`, `GET /v1/submissions?status=`, `GET /v1/accounts/me/builds`.

**S2. Draft editor `/drafts/[draftId]`**
- *Goal:* finish a submission without losing work, and see exactly what blocks it.
- *Layout:* on wide screens, three columns: a sticky section nav with completeness per section, the form, and a sticky submit panel. On medium screens the nav becomes a "Jump to section" menu and the panel moves below the form. On phones a sticky bottom bar holds `SaveStatus` and Submit.
- *Reading order:* header (title, category, origin, `SaveStatus`, Share), notices, **Schematic** first so its measurements can fill fields, the manifest sections, Media, then files from the Discord post (inferred drafts only).
- *Needs:*
  - `FormRenderer` over the draft's manifest revision, autosaving through `draft-sync.ts`. Out-of-bounds values stay in the form, unsaved, with an error (item 33). The category is fixed; another category needs a new draft. A new showcase tag becomes a proposal (X3).
  - Schematic measurements appear as "Use 5 wide" chips beside their fields. Pick the primary schematic. Media shows processing status and limits (item 35).
  - Inferred drafts: an "AI-filled from your Discord post" notice quoting the source messages with jump links, and markers on the fields the bot could not resolve. Post attachments are listed as missing, registered or discarded; the user can re-upload, discard, or take a file from a sibling draft (item 73).
  - A Share dialog for the owner: editors, with a creator picker (item 37).
  - Submit panel: required fields still missing (as links), the last attempt's issues as an `ErrorSummary`, and the record preview of the saved revision with the facts it still lacks (item 38).
- *Edit drafts* (from M4): the header reads "Editing *Build*", and a notice says whether changes publish, partly need review, or all go to review. The panel shows a `Diff` of the changed fields instead of the record preview (item 74). The files section accepts uploads and lets the editor select published attachments to remove (item 81). Credit corrections use P17 claims.
- *States:*
  - Submitting: the form turns read-only and the panel shows a polled `StepFlow` (item 36). On success it redirects to S3, or to P5 with a notice.
  - Needs attention: the form unlocks and issues link to their fields. `retry_exhausted` and `sponsor_unavailable` offer "Try again".
  - Manifest upgraded: "Update form", never applied automatically.
  - Expiring within 24 h: a warning. Once expired the API refuses the draft, so the page links to S1.
  - Edit conflict (412 with `changes`): a `Diff` of the other change and "Start again from the latest version" (item 74).
- *Primary action:* "Submit", "Publish changes" or "Submit changes for review".
- *Data:* `/v1/submissions/drafts/{id}` and its subroutes (items 32–38, 50, 51, 53, 73, 74).

**S3. Submission `/submissions/[id]`**
- *Goal:* one page from review to outcome, for the submitter and for reviewers.
- *Layout:* header (title, new build or edit, status, date), an outcome notice (published with a link, rejected with feedback, stale), then the content beside the sticky review panel (M2). On phones M2 follows the header, so reviewers don't scroll past the build to vote.
- *Content:* a new build shows the P5 body, then the records approval would change. An edit shows a base-to-proposed `Diff` first, then a link to the live build, then records. If reviewers changed a new build, a "Changed since submission" diff appears too.
- *States:* `stale` means the build changed under the edit, so offer "Start a new edit".
- *Actions:* the submitter can withdraw while pending (item 76).
- *Data:* `GET /v1/submissions/{id}` and `/record-preview` (items 6, 38, 75), the vote session.

## Moderation (permission-gated)

**M1. Review queue `/review?tab=builds|attention|corrections|reports|versions|tags|claims`**
- *Goal:* every queue waiting on staff, in one place, oldest first.
- *Layout:* tabs with counts, each shown only to staff who can read that queue. Without `tab`, the page opens the first queue with work. Each tab says in a sentence what it holds, then lists rows that say what the item is, who raised it, and how long it has waited. The tab and page live in the URL.
- *Tabs:*
  - **Builds:** title linking to S3, new or edit, category, submitter, opening date, the tally, and whether I voted, with a "Not voted by me" filter (items 39, 77, 98).
  - **Needs attention:** other people's drafts stuck in `needs_attention`, mostly from Discord intake. They open in S2 with staff access.
  - **Corrections:** matched build or "Unmatched", change count, and when it lapses (item 99). M3 isn't built, so the Review button is disabled and a notice sends staff to the Discord post.
  - **Reports:** a card per build and kind with what members said; mark fixed, dismiss, or take down with a reason for its maintainers.
  - **Version results:** builds with disputed results, opening P5 to settle them (item 99).
  - **Tags** (X3) and **Claims** (X4) are decided in place.
- *Actions:* decisions are plain POST forms that redirect back to their tab with a notice. Rejecting a tag or claim and taking a build down sit behind a disclosure.
- *Data:* `/v1/review-queues`, `/v1/vote-sessions`, `/v1/submissions/inbox`, `/v1/submissions/revisions`, `/v1/review-queues/reports`, `/v1/review-queues/versions/items`, `/v1/tags/proposals`, `/v1/claims` (item 100).

**M2. Review panel (on S3)**
- *Needs:* a weighted tally against the thresholds plus raw counts per option, the options with their multipliers ("Approve ×2"), my vote and weight, and clear vote. Approve and Reject appear only with `can_approve`/`can_reject`. Reject requires feedback, which the submitter sees.
- *States:* an ineligible viewer sees the tallies and why ("Weight comes from your Discord roles"). Once decided, including by threshold or from Discord, the panel shows the outcome. A decision on a moved revision (409) asks for a reload.
- *Actions:* votes are optimistic; decisions are plain POST forms, never optimistic.
- Reviewers cannot amend a pending build. For small fixes they approve, then edit. When a value that decides records is wrong, they reject with feedback: approving would publish the wrong records and send their notifications.
- *Data:* item 40, `POST /v1/submissions/{id}/decision`.

**M3. Correction proposal `/review/corrections/[id]`**
- *Goal:* apply a correction the bot inferred from an edited Discord build-log post.
- Staff reach it from M1; the build's submitter and the requester open it from the Discord link.
- *Layout:* on wide screens, the source message beside the proposed change; on phones the evidence comes first.
- *Needs:* the source message, the matched build with a picker of builds linked to the same message (item 78), a labelled per-field `Diff`, and the expiry. Proposals lapse after 7 days, so there is no reject.
- *States:* if the build or the resolved facts changed since matching, offer "Review again" (re-match). Once applied, a receipt links to P6.
- *Primary action:* apply.
- *Data:* `/v1/submissions/revisions/{id}`, `/match`, `/approve`.

**M4. Edit build (POST `/builds/[id]/edit`)**
- Not a screen. P5's edit button posts here; it resumes the viewer's edit draft for the build or creates one (item 96), then redirects to S2. A GET shows a one-button confirmation, so following a link never creates a draft.
- Moderators use this path too. The web does not use `GET /builds/{id}/form` or `PATCH /builds/{id}`, so there is one editor and one review path (item 10).

## Admin (permission-gated)

Before launch: X2, plus X3 and X4 (M1 tabs) and X5 (on P13). Later, since Discord already covers them: X1, X7, X8. `/admin` pages share `AdminNav`.

**X1. Runtime settings `/admin/settings`** (later)
- A `SettingsList` section per `x-squid-group`, with channel and role comboboxes for the owner guild, and unknown IDs shown as such. Saving a group sends only its fields with `If-Match`; on a 412, reload and keep the edits that don't conflict. Item 43.

**X2. Error reports `/admin/errors`, `/admin/errors/[ref]`**
- *Goal:* find what broke, for whom, and whether work was lost.
- *Layout:* a reference lookup (an exact match opens the detail), daily counts by surface, URL filters (surface, code, work lost, dates), then the table. Detail: the message, facts (surface, origin, code, correlation ID, matching references), context, then the traceback and log tail, both collapsible and copyable.
- No delete or "clear all": reports expire, and deleting destroys evidence. Item 44.

**X3. Tag proposals (M1 tab)**
- Name, value type, proposer and date, pending by default. Approve, reject (with a confirm), and archive an approved tag, each sending the revision shown. Restriction aliases are a staff action on P20. Items 23, 79.

**X4. Alias claims (M1 tab)**
- Claimant, name, credit count and date. A row expands into the claimed credits (build, role, current owner) with checkboxes, and the claimant's linked identities as evidence. Approve the selected credits ("Replace current owner" sends `reassign`, after a confirm), or reject. Items 26, 80.

**X5. Profile moderation (on P13)**
- A staff "Clear profile" action with `If-Match`. Its button opens `?confirm=clear`, where a danger notice lists what is cleared above the POST form. No lookup page: staff reach profiles from builds and claims.

**X7. Record operations `/admin/records`** (later)
- The recompute queue (pending and failed), drift, and "Recompute all" behind a confirm. Inspecting and recomputing one record happen on P8. Item 46.

**X8. Versions `/admin/versions`** (later)
- A table with editable rows and an "Add version" dialog. The edit confirm warns that every build using the version is re-recorded. Delete works only for unused versions and shows `VERSION_IN_USE` inline. Item 47.

## Deferred: stays in Discord

- **Per-guild configuration:** starboard, welcome relay, redstoner role, voting emojis and weights, posts, reactions and sync. The web has no per-request guild membership (`settings.server.*`, `starboard.*`). If added later, they reuse `SettingsList` and `DataTable`.
- **Permissions (X6):** the web could serve only global admins, and `/access` already does it with guild context. Item 45 stays for the CLI.
- **Flows that start from a Discord message:** picking a category for an uncategorized inferred candidate, requesting a recalculation, log-deletion votes, server polls, and recounts. The web shows only their results (S1, M1, M3).
