# Make Squid UI screens easier to author

Proposed work. Start with the draft file picker. A screen author should be
able to describe the files, how to identify each one and what the user can do
with it. Squid UI should keep each page's text, picker and actions together as
the available space changes.

## First milestone

Migrate one screen at a time. Compare each change with the current
[screen gallery](../bot-screens.md#build-and-preview-a-screen). Record how
much layout and bookkeeping code disappears, how many interactions the
common task takes and what happens with long translated labels. Keep the
simpler design if both versions serve the same screens equally well.

### 1. Plan collection rows and their controls together

[Draft files](../../squid/bot/submission/ui/drafts/files.py) groups files by
five, builds a picker for each group and paginates the resulting stacks.
[Record holders](../../squid/bot/catalogue/build_records.py) also assembles
pages by hand, switching between buttons and a menu.

Prototype a collection widget using the existing selection, layout offers
and pagination machinery. Try this shape in the file editor before settling
on a public API.

```python
ui.collection(
    files,
    key="files",
    identity=lambda file: file.id,
    render=self.file_summary,
    label=lambda file: file.filename,
    selection=self.selected_file,
    on_select=self.select_file,
    actions=self.file_actions,
)
```

The widget supplies alternatives with the same actions. The planner chooses
which rows fit and includes only their controls. Try inline actions first,
then a shared picker with actions for the selected item. Let authors offer
a compact row or a detail view. Extend the planner only if existing offers
cannot express the relationship between a page and its controls.

Select a file, reorder the list and shrink the available space. Selection
must follow the file by ID. Removing it must leave no active file actions.
Try record holders next. Keep direct actions for a single holder and show
each tied holder on a separate line up to the catalogue's holder limit.

### 2. Keep choices distinguishable after shortening

Pass full labels from the file editor. Today both the editor and the
[Discord planner](../../packages/squid-ui-discord/src/squid_ui/ext/discord/planning/composition/projection.py)
can shorten them before anyone compares the visible options.

Fit each menu's labels together after localization. When two shortened
labels collide, preserve the distinguishing text, such as `v1.litematic`
and `v2.litematic` at the ends of two long filenames. Use descriptions
where available. Report remaining ambiguity in the plan. Never change
option values or routing keys.

Share the fitting logic across message and form choices. Each target
supplies its limits. Check that short labels stay unchanged and that users
can pick the intended file from a menu of near-identical names.

### 3. Edit existing values without losing data

The [submission editor](../../squid/bot/submission/ui/sections.py) splits
fields across modals and compares submitted input with displayed defaults
to preserve unchanged answers. Move that comparison into the form layer,
which knows what the frontend actually displayed.

Start with a change set on submission. Keep the original values and revision
through validation retries. Distinguish an explicit clear from an unchanged
field. The application still parses domain-specific answers, checks the
revision and decides how to handle a conflict.

For an answer too long to edit in one input, offer a complete editing path
such as editing links individually. Until one exists, explain the limit and
prevent replacing the answer with a partial value. Verify that changing a
neighboring field preserves the entire answer, including after a retry.

Then try grouping related fields across modals with the existing
[Editor and Wizard](squid-ui-composition.md). Keep dimensions together.
Use a second form to decide which grouping rules belong in the framework.

## Follow-up experiments

These can proceed independently. Each should demonstrate a benefit in an
existing screen before adding a public API.

### Replay interactions in the preview

Record a path through the [preview](../../scripts/ui_preview.py) using
scenario, locale, control keys, selected values and fixture form inputs.
After a code change, replay it from fresh fixtures through the staging
harness. Stop at the first missing or ambiguous control and show the last
successful step. Never reuse live interaction IDs.

Start with reopening a nested draft form after a reload. Then let authors
inspect the state changes and render causes at each step, select an element
to see its component and rejected layouts, and replay with long translations,
large lists, missing data or slow requests.

### Make progressive loading convenient

Try composing resources, Suspense and ErrorBoundary in a catalogue region.
Show the first loading indicator only after a delay. Keep previous results
visible during refresh, retire superseded reads and offer a local retry on
failure. Keep unrelated controls usable when their bindings remain valid.

Use the [page-loading benchmarks](../../scripts/benchmarks/page_loading.md)
to compare time to usable results and message writes for fast and slow
reads. A fast read should avoid a loading flash. A late result must never
replace a newer selection.

### Reconcile stateful children by key

Try a parent that declares one editor per file during render. Let the
runtime reuse a child by parent, component type and stable file ID. Define
how new inputs reach a retained child without overwriting local edits.
Keep explicit child instances available for shared state.

Prototype this last because it changes component lifetime. Reordering files
must retain edits. A discarded render must leave the delivered children,
inputs and services untouched. Only a committed removal should unmount the
last placement. Compare with an explicit dictionary of children before
adopting the extra runtime complexity.
