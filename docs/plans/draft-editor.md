# Draft editor

Follow-up to the [submission form redesign](submission-form-redesign.md). It covers new
submissions and edits to existing builds. Layout lives in the web client and shared rules
in core.

The six sections below were finished on 2026-12-24. The four decisions near the end are still
open, and nothing that depends on them has been built.

## Form order

1. **Files and links** can prefill answers before the user starts typing.
2. **Compatibility** sets the editions used to filter tag choices.
3. **Door** groups type, door dimensions, expandability, patterns and restrictions.
   Adapt this card to the build kind. Keep the facts that name the build together.
4. **Size and timing** groups overall build dimensions, volume and movement timings.
5. **About the build** holds the name, description, community tags and measurements.
6. **Credits and completion** covers contributors, completion date and evidence.

Show the edit summary and submission issues after these cards when relevant.

## 1. Fix editing and preview errors first

- Reproduce lost keystrokes in `UnitField` on mobile. Check the first digit, decimal input,
  signed reset times, unit changes and autosave. Preserve unfinished input through a save.
- Reapply the visible search text when a combobox reopens. A selected option's label alone
  should still let the user browse all options.
- Trace Door → Entrance → Door from saved answers through the record preview. When width
  and height survive the switch, the heading and preview should show them too.
- On a fresh edit, show the existing build immediately. Remove the first-change message.
  Keep the last good preview visible during refresh and flag failed refreshes.
- Show Records only when there are results. Drop the disclaimer and missing-field prompts.
  Keep the submission checklist responsible for missing answers.

## 2. Make room for editing

- Use the wide container (96rem) for the heading and equal columns. Keep Edit/Preview on
  narrow screens. Extend the sticky bar's background and border to the viewport edges,
  aligning its controls with the editor. Check anchor jumps clear the bar at every width.
- Move Build kind above the split so Files and links and the first preview section start
  level. Try a compact “Door ▾” selector in the page header with “Build kind” as its
  accessible label. Avoid repeating a category-only eyebrow. Keep generated names visible.
- Put Share and Delete beside the title as labelled icon buttons. Connect Share to the
  draft editor list, add and remove operations. Respect viewer permissions and keep delete
  confirmation.
- Show Saved (icon only on mobile), a clickable 3/5 indicator and Submit. Keep edit actions
  explicit about publishing or proposing. Show failures, offline status and conflicts in text.
  The progress popover links to missing fields and other blockers, switching back to Edit
  and revealing collapsed fields before focusing them.
- Remove repeated progress, idle messages and empty change summaries. Keep the public edit
  comment accessible. Retain actionable errors, staff requests and review consequences.
- Mark required inputs with an accessible red asterisk. Use tappable info popovers for
  definitions from the [rules](../door-rules.md). Give optional radio groups a Clear action.
  Keep disclosure controls below their content even when open. Reveal existing answers
  and errors automatically and retain answers when collapsed.

## 3. Combine files and links

- One clickable drop zone. Explain that a schematic can prefill build details. Keep undo.
  List supported formats and limits in the info popover. Expose the configured schematic
  limit separately from media limits and check it before uploading.
- Show uploaded and published media together as thumbnails with preview, playback,
  processing, removal and undo. Reflect pending removals in the preview. Keep schematic
  rows with primary selection, licensing and sharing controls.
- Move links here from About. Keep one empty row ready for pasting, infer the type and
  allow overrides. Use the same trailing empty row for versions and credits. Empty rows
  never autosave, affect validation or appear in an edit summary.

## 4. Group measurements and timings

- Reuse a single-row width × height × depth control on phones and desktop. Use Door
  dimensions and Entrance dimensions, with optional depth and individual axis labels.
- Place volume alongside build dimensions. Derive it until explicitly entered, allow
  volume alone and flag conflicting exact measurements. Use the existing precision rules.
  Move the orphaned approximation checkbox to a group-level ≈ toggle for build dimensions.
  Keep volume precision independent.
- Keep the main timings visible. Group visible and reset times with timing convention
  under More timing options where applicable. Explain how each timing is measured.
- Add independent ≈ toggles for extender extension, retraction and both reset times.
  Carry flags through the manifest, build spec, storage, edit history, previews and
  catalogue. Clear a flag with its timing. Follow door record rules by excluding only the
  approximate measurements from exact comparisons.

## 5. Simplify versions and classification

- Let people choose Java, Bedrock or both and move on. Keep Java selected on new web
  drafts. Show the effective release beside each selection. The web submission default
  is the latest release of each selected edition.
- Put specific versions, ranges and servers behind one disclosure. Open it for existing
  details or errors. Use compact From and To rows per selected edition, with a trailing
  blank row for split ranges. Support exact and open-ended claims, explain how the newest
  release carries forward and preserve exclusions when editing.
- Include server presets in version search. Show the selected server as a removable
  attribution and preserve server-only evidence separately from general compatibility.
- Group restrictions by wiring placement, animated, component and miscellaneous. Expose
  the group in form options. Search across groups, hide empty headings and shorten the
  action to “Propose ‘name’”.
- Scope tag choices and validation by build category. Preview incompatible answers before
  switching. Use the same catalogue naming rules for the eyebrow, preview and saved build.
- Bring category changes into the edit form. Preview the destination fields and losses,
  preserve shared facts and show the change in the diff. Extend proposal review for
  users without reclassification permission. Only authorized editors can apply a move
  directly. Preserve the build ID, revision checks and history.

## 6. Make attribution easier

- Keep the submitter prefilled. Search for public creators or enter a plain name. Show
  linked identities without exposing provider IDs. Preserve credit order, roles, custom
  contributions, Unknown and Common. A name match alone never establishes ownership.
- Use Completion date with a calendar, Today and support for year-only and month-only
  entries. Rename “How you know” to Completion evidence.

## Decisions

- Entrances share the Glass, Full Lamp, Hidden Lamp and Hidden Sand patterns with doors.
  Every existing Entrance and Utility pattern stays.
- A door is Expandable, Tileable or neither. The choice sets the matching restriction tags,
  which the restriction picker then leaves out, and reveals the tier and the other sizes.
- A year or month of completion counts from its end, so a more specific date within it
  holds the record. A year and its December still tie.
- Duplicate copies a draft's answers, credits, files and links. It leaves out the completion
  date, its evidence and the draft's editors. Edits of published builds cannot be duplicated.

## Verification

Walk through a new door, an extender, a shared draft and a published edit on a phone and
desktop. Check keyboard navigation, reload after autosave, and compare the preview with
the submitted result. Run focused checks for the affected core and web code, including
the catalogue build and bundle budget.
