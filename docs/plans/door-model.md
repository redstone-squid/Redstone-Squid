# Fixed, expandable and tileable doors

Design for section 4 of [scaling-doors.md](scaling-doors.md). Not started.

## Problem

Every door has one opening, size, volume and set of timings. When `doors.parameterization` is
set, those describe an example instead of the door, and nothing in the types says so:

- Volume and size sorts and filters rank an expandable door by its example.
- `door_candidate` drops the example's opening, volume and timings by hand. Other readers have to
  know to do the same.
- An expandable door without formulas looks fixed unless the reader also checks its tags.
- A tileable door has nowhere to put its tile, so its example stands in for it.

## Model

`DoorSpec` gets a `form` in place of `parameterization` and the measurements it inherits from
`EntranceSpec`:

```python
type DoorForm = FixedDoor | ExpandableDoor | TileableDoor

class DoorMeasurements:            # one door someone built and measured
    opening: Opening | None
    dimensions: Dimensions
    volume: ReportedVolume | None  # only when it isn't width x height x depth
    timings: DoorTimings           # including which are approximate

class FixedDoor:
    measured: DoorMeasurements

class ExpandableDoor:
    formulas: ExpansionFormulas    # today's DoorParameterization; can have no branches
    example: DoorMeasurements | None

class TileableDoor:
    tile: DoorMeasurements | None  # None until someone adds it
    example: DoorMeasurements | None
    description: str | None
```

There is no `door.volume` or `door.opening`. Code that wants one has to match on the form, so the
type checker finds the places that never decided.

`Build.pictured` returns the measurements of the door in the photo and schematic, whatever the
form. Schematic checks, previews and photo captions use it. Nothing that compares doors does.

### Tags

The form decides the family: an expandable door has *expandable*, a tileable door has *tileable*.
*Infinite* and *finite* need an expandable door, *full* and *semi* a tileable one. The editor sets
the form and offers only its tiers, and a mismatched tag is a validation error. Someone who picks
only the *expandable* tag gets an expandable door without formulas.

## Storage

- `doors.form`: `fixed`, `expandable` or `tileable`, not null.
- `doors.scaling`: JSONB with a schema version, holding the formulas or tile and the example.
  Null exactly when the form is `fixed`.
- A fixed door keeps its measurements in the `builds` and `entrances` columns. For the other forms
  those columns are null.

Null columns make a mistake visible. A query that forgets about expandable doors leaves them out or
sorts them last, which is what section 7 wants without a chosen size. Today it silently uses the
example. The cost is that SQL can't filter by an example's measurements, and no screen should.

## Migrating existing doors

| Now | Becomes |
| --- | --- |
| No formulas, neither tag | Fixed, unchanged |
| Formulas, no tileable tag | Expandable, with its measurements as the example |
| Expandable, infinite or finite tag, no formulas | Expandable without formulas, same example |
| Tileable tag, no formulas | Tileable without a tile, same example |
| Tileable tag and formulas | Tileable without a tile. The formulas' text goes in `description` |
| Expandable and tileable tags | Listed for a person to decide; the migration stops until none remain |

First run a read-only audit that counts each row in production. The local database is empty, so
the size of each group is unknown.

Drafts, pending edits and saved undo documents name `parameterization` and the old measurement
fields. The migration rewrites drafts and pending edits. History stays as it was recorded, and one
converter on the new type reads the old documents. `build_history_snapshot_v1` needs a v2.

## Rankings don't change

This step only changes how doors are described, so a full recompute before and after must give the
same winners. That comparison is its main check. To keep it true:

- An expandable door with formulas competes only through them, as now.
- An expandable door without formulas still competes on speed at its example's opening, but not on
  volume.
- Tileable doors keep competing as now until section 5, which gives them their own records and
  bumps `RANKING_VERSION`.

## Range records on a page

`WonSpans` compares all of a door's range records each time its page loads. There is one per
combination of its restrictions, so the number doubles with each restriction. Store the answer
instead: a `headline` flag on `door_span_holders`, set when ranges are published. The page then
loads only the records it shows, and creator pages can list ranges with one query. This needs a
migration, so it ships with this one.

`record_headlines` isn't the place for it, because its rows point to records at one size.

## Order

1. The audit script.
2. `headline` on `door_span_holders`, and ranges on creator pages.
3. `DoorForm` with its converters and the migration, with the recompute comparison.
4. Move readers to the form: record candidates, titles, listings and sorting, search, schematics,
   edits and recalculation, inference.
5. The form's question in the submission editor on the web and in Discord.
6. The API's `DoorDetails` as a union on `form`, then the build page and Discord card. They keep
   today's layout; section 7 redesigns them.

Steps 3 to 6 ship together, since the old columns lose their meaning at the migration.
