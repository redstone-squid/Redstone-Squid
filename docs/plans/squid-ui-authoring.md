# Make Squid UI screens easier to author

## First milestone

Implemented in the draft and saved-build editors and the record preview.
Use the [screen gallery and staging harness](../bot-screens.md#build-and-preview-a-screen)
to check the reading order and exercise the controls.

### 1. Keep each row with its commands

[Draft files](../../squid/bot/submission/ui/drafts/files.py) shows Replace
and Remove directly for one file. This saves one selection. For several
files, supply one row per file and the actions for the current selection.

```python
rows = [
    widgets.CollectionRow.from_choice(
        ui.choice(file.filename, key=str(file.id)),
        summary=self.file_summary(file),
    )
    for file in files
]
return widgets.collection_view(
    *rows,
    key="file",
    page_size=5,
    selected=self.selected_file,
    detail=self.file_actions(selected) if selected else None,
    on_change=self.select_file,
    placeholder="Choose a file to manage…",
)
```

The planner fits the list and picker together. In staging, reordering seven
files and reducing the menu capacity to two both kept the selected file in
view. Paging away or removing that file hid its actions.

[Record holders](../../squid/bot/catalogue/build_records.py) keeps direct
buttons for a single holder. For ties, each `CollectionRow` pairs a bullet
with its Compare and Open choices. The current build gets an empty tuple.
Up to six holders appear per page, one per line.

Both screens dropped their page-building loops. Together the files grew by
one line. The gain is that authors no longer match controls to page offsets.
Each screen still decides when direct buttons make sense.

### 2. Keep choices distinguishable

Pass full labels and descriptions. Discord and Slack fit each menu after
localization. When prefixes collide, keep both ends, then try the first
difference if necessary. Long filenames ending in `v1.litematic` and
`v2.litematic` stay distinct without changing their keys. Check the plan for
`composition.warning` or the Discord form's `warnings` when choices still
look identical. Supply a meaningful description to resolve the ambiguity.

### 3. Edit existing answers safely

`event.changes` contains parsed edits, including clears, compared with the
original answers even after validation retries. The workspace still owns
revision checks. Discord rejects oversized editable defaults. Use
`ui.forms.TextParts.from_field` to split one into numbered inputs and
`parts.apply(event.changes)` to restore untouched text.

[SectionModals](../../squid/bot/submission/ui/sections.py) keeps dimensions
together and balances timing groups. Long answers get named buttons beside
“Other fields” so editing a name never requires paging through links. In
staging, editing the middle of a 9,804-character description preserved both
ends. Changing a link on the second form preserved the other 89 links.

Drafts save each change immediately. Saved builds already have a review step.
Both reuse the same modal grouping without adding another save or review
step through [Editor or Wizard](squid-ui-composition.md).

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
