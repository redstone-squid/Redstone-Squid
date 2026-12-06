# One typed representation of a build's editable fields

Phase 1 is done.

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
vocabulary and the model's encodings:

```python
@dataclass(frozen=True, slots=True, kw_only=True)
class BuildSpec:
    category: BuildCategory | None
    display_name: str | None = None
    description: str | None = None
    dimensions: Dimensions = (None, None, None)
    versions: tuple[str, ...] = ()
    version_spec: str | None = None
    restrictions: Restrictions = Restrictions()   # names by restriction field, plus unresolved names
    patterns: tuple[str, ...] = ()
    showcase_tags: tuple[ShowcaseTag, ...] = ()
    credits: tuple[Credit, ...] = ()
    links: tuple[Link, ...] = ()
    completion_time: str | None = None
    server: ServerLocation = ServerLocation()
    details: DoorSpec | ExtenderSpec | None = None   # must match category
```

`category` can be `None` because inference and recalculation collect fields before anyone
knows what kind of build it is; `Build.from_spec` rejects that.

The model converts in both directions, so construction lives in one place:

```python
build = Build.from_spec(spec)       # used by submission and draft preview construction
spec = build.spec()                  # replaces build_values, answers_from_build's reads, recalculation_values
build.apply(spec)                    # writes only the fields that differ from build.spec()
```

### Edits are two specs

An edit is the spec before and after. Every editing interface already starts from the
current build, so it can produce a complete `after`:

```python
before = build.spec()
after = replace(before, description="Faster", details=replace(before.details, opening_time=12))
changes = before.changes_to(after)   # field names that differ, for review, auth and history
```

This replaces `BuildEditPatch`, its 38-field `combine`, `from_attributes` and the `UNSET`
handling. An HTTP `PATCH` overlays the supplied fields on the loaded spec. Recalculation
merges the inferred spec into the current ones with its own rule (non-empty values win) and gets
an `after`. Edit snapshots are `spec.to_json()`.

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
2. **Edits.** Replace `BuildEditPatch` with before and after specs. Rewrite `edit_values`,
   `edit_schema` and recalculation on top of them. Migrate stored edit snapshots and pending
   edits to the new JSON.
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
