# Submission form redesign

## Problem

Both editors render the form manifest section by section: the web as one card per section in
manifest order, Discord as one Edit row per section. A door has 47 fields in 9 sections. The
result reads like a database record, not like describing a door:

- **No live result.** The build page is behind a Preview toggle and the record preview sits
  under the checklist. A submitter can't see what an answer changes while giving it.
- **Asks what the schematic knows.** Overall size and "Works in" are blank inputs although
  schematic inference measures the build and reads its data version.
- **Rare options are always open.** Door expansion shows three Fixed/Adjustable toggles; the
  schematic license and attestation follow the visibility choice in the same card.
- **Clutter around measurements.** Each timing has an "Approximate" checkbox under it, and the
  "More details" disclosure indents a second block of timings.
- **Files.** Two large drop zones fill the first screen, uploaded images show no preview, and the
  help text says what the layout should make obvious ("Upload it first: …").
- **Fixed category.** A draft cannot move to another category; the submitter starts over.
- **Discord** needs about six modals for a new door, and its panel lists field labels instead of
  the card being made.

## Approach

The manifest stays the contract: field IDs, labels, rules, options and validation. Sections mean
"these belong together"; Discord still pages modals by them, and the Minecraft and CLI clients
have nothing else. Layout belongs to each client.

### Web

- **Form and result side by side.** The form takes one column; the build page preview and its
  records fill the other and refresh after each save. Narrow screens keep the Edit/Preview toggle.
- **Hand-written layout per category**, placing fields by ID. Fields a layout doesn't place render
  generically at the end, so a new manifest field is never lost.
- **Door spec:** type, opening size and timings as one compact block. Timings are a small table
  (opening and closing × time, visible, reset) with no disclosure. "Approximate" is a toggle
  inside the input rather than a checkbox under it.
- **Optional depth stays hidden** until asked for: door expansion behind "This design scales",
  license and attestation only after choosing Anyone, and both next to the schematic they concern.
- **Files:** one compact drop zone for schematics and media, with thumbnails for images.
  Measurements from the schematic fill empty fields directly, marked as measured, with undo.
- **Tags:** patterns, restrictions and tags stay separate answers, each with its own picker, but
  share one visual design in one section. Community tags and measurements merge into a single
  picker.
- **Credits** default to the submitter as creator, shown as one line until changed. Completion
  date is a date picker.
- **Copy:** no help text that restates the label or the layout.

### Discord

The panel shows the build card and its records, then four buttons: Size and timing, Tags, Name
and credits, Files and sharing. What is still missing is one line under the card. `/submit` with
an attachment creates the draft and runs inference at once.

### Category change

A draft can change category. Answers to fields the new category shares are kept; the rest are
deleted, and the editor lists them first. This is a draft operation in core, checked against
the draft's revision like field edits, but it can't be undone. Drafts based on a published build
keep that build's category.

## Order

1. Web: preview beside the form.
2. Web: door layout, timing table, hidden optional depth, copy.
3. Web: file previews and direct schematic fill.
4. Category change, core first.
5. Discord panel.
6. Layouts for the other categories, then the build edit screens.

## Decisions

- Server compatibility claims stay in the submit form, as secondary options of "Works in".
- A proposed tag does not block submission. The build publishes with the name unresolved.
- Patterns, restrictions and tags are not merged; only community tags and measurements are.
