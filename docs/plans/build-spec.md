# One typed representation of a build's editable fields

Phases 1 and 2 are done.

## Problem

A build's editable fields (size, opening, timings, restrictions, credits, links, and so on)
have no type of their own. Each feature that reads or writes them defines its own shape and
its own field-by-field translation:

| Shape | Where | Converted by |
| --- | --- | --- |
| `Build` and subclasses | `builds/models.py` | |
| `BuildInput` and `*DraftDetails` | `builds/domain/models.py` | `BuildInput.finalize` to `Build` |
| `BuildEditPatch` | `builds/application/editing.py` | `apply` to `Build`, `combine`, `from_attributes` |
| HTTP edit models (`DoorPatch`, ...) | `builds/application/edit_schema.py` | `edit_attributes` to patch names |
| Edit snapshots (JSON) | `builds/application/edit_values.py` | `build_values` from `Build` via a patch |
| Form answers | `submissions/application/forms.py` | `answers_from_build`, `patch_from_answers`, `project_submission` (prefill) |
| `NormalizedSubmission` | `submissions/domain/finalization.py` | `normalize_submission` from answers, `_to_build` to `Build` |
| Draft preview | `submissions/application/build_target.py` | `preview_build`, a second answers-to-`Build` path |
| `RecalculationFacts` | `submissions/application/recalculation_values.py` | `from_draft`, `patch`, `recalculation_values` |

Each fact has up to three names: the form's (`opening_time`, `description`,
`movement_orientation`), the patch's (`normal_opening_time`, `extra_user_info`,
`extender_orientation`) and the model's (`normal_opening_time`, `description`,
`orientation`). Some values have different encodings too: a door orientation is `"skydoor"` in
answers and `"Skydoor"` on the model, and an extender direction is `"vertical_up"` in answers and
`"Upward"` on the model. Most translations go through `dict[str, Any]` keyword arguments, so the
type checker cannot catch a field one of them forgets. `docs/new-build-attribute.md` is long
because adding an attribute means editing every row above.

Ownership is also inverted. The form that edits a saved build lives in submissions, so
`builds/application/services.py` and `category_edits.py` import submissions, and submissions
imports builds throughout.

## Design

### `BuildSpec`

A frozen value in `builds/domain/spec.py` holds every editable fact in the model's
vocabulary and encodings: name, description, size, versions, tag names with the
`unresolved` ones, credits, `links`, completion time, server directions, and `details`, which
is a `DoorSpec`, `EntranceSpec` or `ExtenderSpec` matching the category.

`category` can be `None` because inference and recalculation collect fields before anyone
knows what kind of build it is; `Build.from_spec` rejects that.

The model converts in both directions, so construction lives in one place:

```python
build = Build.from_spec(spec)   # submissions and draft previews
spec = build.spec()
build.apply_spec(spec)          # writes only the fields that differ from build.spec()
```

### Edits are documents over a build's state

`BuildState` in `builds/application/edit_values.py` is a spec plus the two things an edit can
change that need more than the model: showcase tags, which need the tag catalogue, and the
verified flag. Its `document()` is the spec's JSON with those two keys beside it.

An edit supplies some keys of that document; `details` may hold only the fields that change.
`state.edited(changes)` validates them into a new state, `diff` produces a document from two
states, and `changes_to` lists changed fields for review and authorization, with detail fields
under their own names. Undo replays the whole `before` document. Recalculation merges the
inferred spec into the build's (found values win) and gets the new state directly.

### The build form belongs to builds

The generic form engine (`FormManifest`, `FormField`, visibility and validation rules, now in
`submissions/domain/forms.py`) does not depend on builds or submissions; it moves to
`squid/core/forms`. The build manifest and one binding between its field IDs and
`BuildSpec` move to `squid/core/builds/form`:

```python
answers = BUILD_FORM.answers(spec, catalogue)             # spec to answers, catalogue keys for tag names
spec = BUILD_FORM.spec(category, answers, catalogue)      # answers to spec, unknown names kept as unresolved
```

The binding replaces `answers_from_build`, `patch_from_answers`, the field mapping in
`project_submission`, and `preview_build`. It handles pinned revisions whose field IDs differ, such as
`creators` before revision 5.

Submissions keeps what is specific to submitting: drafts, intake, schematic rights,
artifacts, sponsors and finalization. `NormalizedSubmission` becomes that envelope plus a
`BuildSpec`, and `SubmissionBuildPreparation` resolves tag keys and calls
`Build.from_spec`. Builds stops importing submissions.

## Phases

1. **Spec and construction.** Done. `BuildSpec` replaced `BuildInput`, its draft details,
   `RecalculationFacts` and the stored inference payload. Inference returns `InferredSpec`
   (a spec plus source messages and review notes), and `Build.from_spec` builds both
   submissions and draft previews. `Build.spec()` arrives with phase 2, its first user.
2. **Edits.** Done. `BuildEditPatch` is gone. An edit is a document over `BuildState` (a spec
   with showcase tags and the verified flag), applied with `Build.apply_spec`; review and
   undo compare state documents. `BuildChanges` is the HTTP body in spec names. Entrances got
   `EntranceSpec`, so their opening and timings survive category changes. Pending build-edit
   votes were migrated. Recalculation snapshots now hold whole state documents; proposals
   made before the change need renewing before approval.
3. **Form.** Move the engine to `squid/core/forms` and the manifest and binding to
   `builds/form`. Delete the per-feature answer mappings and the builds-to-submissions imports.
4. **Cleanup.** Move the `StagedMedia`, `StagedTags` and `StagedCredits` mixins onto the model,
   whose local imports of `builds.models` remain from when `BuildInput` shared them. Drop
   the submission copies of `DoorOrientation` and `ExtenderOrientation`. Shorten
   `docs/new-build-attribute.md`.

Door timings move to the `*_timing_variants` tables as part of the records-ownership work.
`DoorSpec` and `ExtenderSpec` keep their timing fields until then.

## Decisions

- The HTTP edit API takes `BuildSpec` names. `web/` and the generated client change with it.
- Phase 2 migrates stored edit snapshots and pending edits to the `BuildSpec` JSON, so history
  and undo keep working.
