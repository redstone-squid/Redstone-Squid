# Fixed, expandable and tileable doors

Section 4 of [scaling-doors.md](scaling-doors.md). Built.

## Problem

Every door had one opening, size, volume and set of timings. With `doors.parameterization` set,
those described an example instead of the door, and nothing in the types said so. Sorts and filters
ranked an expandable door by its example, one without formulas looked fixed unless the reader also
checked its tags, and a tileable door had nowhere to put its tile.

## Model

`Door.form` is one of three types in `squid/core/builds/domain/door_form.py`:

- `FixedDoor(measured)`
- `ExpandableDoor(formulas, example)`. The formulas can be missing or only a description.
- `TileableDoor(tile, example)`. The tile is missing until someone measures it.

Code that compares doors matches on the form. `Build.pictured_size` and `Entrance.pictured` return
the measurements of the door in the photo and schematic, whatever the form. Previews, captions and
schematic checks use them.

The door's tags decide its form, or else its formulas or tile do. The editor asks for the form and
offers only its tiers: infinite and finite for an expandable door, full and semi for a tileable one.
Saving the answer adds the *expandable* or *tileable* tag when no tier is chosen.

### Documents stay flat

`DoorSpec` keeps the pictured door's measurements beside `parameterization` and `tile`. Submissions,
pending edits, history and undo all store that document, so none of them needed converting, and
`build_history_snapshot_v1` reads the example back from its new place.

## Storage

- `doors.scaling` is JSONB holding an `ExpandableDoor` or `TileableDoor`. Null means fixed.
- A fixed door keeps its measurements in the `builds` and `entrances` columns. For the other forms
  those columns are null.

Null columns make a mistake visible. A query that forgets about expandable doors leaves them out or
sorts them last, which is what section 7 wants without a chosen size. Today it silently uses the
example. The cost is that SQL can't filter by an example's measurements, and no screen should.

## Existing doors

Production on 2026-12-27, including doors that are not approved:

| Before | After | Doors |
| --- | --- | --- |
| No formulas, neither tag | Fixed, unchanged | 8187 |
| Formulas, no tileable tag | Expandable, with its measurements as the example | 357 |
| Expandable, infinite or finite tag, no formulas | Expandable without formulas, same example | 34 |
| Tileable tag, no formulas | Tileable without a tile, same example | 2 |
| Tileable tag with formulas or an expandable tag | The migration stops; a person decides | 0 |

The migration doesn't add the *expandable* tag to doors that have only formulas, so the tag filter
still misses them.

What the counts say about expandable doors:

- Most examples are incomplete. Only 23 of the 357 with formulas have an example opening, while 168
  have a size or volume and 18 a timing. So a page often can't say "Shown at 5×3", and must not
  present the size as if the opening were known.
- 90 of the 391 have nothing to compute with: 34 have no formulas, and 56 have only descriptive
  text. Their pages and rows need a layout for a door that is known to expand, but not how.
- A door has up to 10 restrictions and 368 range records.

## Rankings

This step only changes how doors are described, so every candidate, title and history snapshot is
the same before and after the migration. An expandable door without formulas still competes on speed
at its example's opening. Tileable doors keep competing by their example until section 5.
