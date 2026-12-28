# Expandable and tileable doors

An expandable door is stored as a fixed door with an optional `parameterization`. Its size,
volume and timings describe one example build, and every reader has to remember that. Many
don't: titles, lists, sorting and the build page often present the example as the door.
Tileable is mostly handled as an exception to expandable.

## Decisions

- A door is **fixed** (one opening and its measurements), **expandable** (supported openings,
  formulas and an example build) or **tileable** (a repeated tile and an example build).
- Expandable doors compete with fixed doors at every opening they support, and with each other
  in expandable records.
- Tileable doors compete only with tileable doors, by volume per tile. Each tile has its own
  input, so five tiles side by side are not a 5-wide door. Tile size is part of the category:
  a 1-wide tile never competes with a 2-wide one.
- Whether a record is saved affects listing, search and notifications. A visitor can open any
  opening and get a normal page.

## 1. Don't let one vague door block a category

Done. A door whose source leaves some openings unresolved competes only at the openings it settles,
as in point lookups. `DoorRegionResult.unsettled_build_ids` names these doors, and record pages list
them below the winning ranges.

A door still fails its whole category when it definitely supports openings the solver can't compare,
such as a width and height that both vary with a depth of `x*y`. Leaving it out could name the wrong
winner. Registered width ranges (`squid/core/door_ranges`) still fail on any unresolved opening.

## 2. Expandable records

Divide each category's winning regions by what stays fixed: **N high**, **N wide**, **square**,
or **any width and height**. Depth is part of the group when it isn't 1.

- An expandable door creates the group that describes its own opening. A door that expands both
  ways also competes in the narrower groups that already exist, but creates none of them.
- A formula outside these groups, such as `n × (n+1)`, keeps its ranges on the door and creates
  no record until we see enough of them to name a group.
- Only *smallest* has ranges. Other criteria are answered at one opening at a time.
- Record pages list one line per winning range: the openings, the holder and its volume formula.
- These records appear in lists, search and on door pages. "Held since" is left out,
  because a range can shrink or split when a door arrives.

Storage, record pages, lists and search are done: `door_span_records` holds each group with its
winners, `door_span_holders` finds them by build, a listed series links to its groups, and search
answers a size with the range that includes it.

## 3. Records on a door's page

Done, on creator pages too. `door_span_holders.headline` marks the records a page shows, and is set
when ranges are published. A door that wins any range counts as a record holder.

Show the ranges a door wins, against every door first:

> Smallest 3 High Door: 7 to 8 wide, 10 wide and up
>
> Smallest Expandable 3 High Door: 7 wide and up

Omit the expandable record when both ranges match, since the broader one implies it. Records at
single openings inside a listed range are omitted too.

## 4. Model

Built; see [door-model.md](door-model.md).

Replace the nullable `parameterization` with the three kinds above, so code that wants an
opening or a volume has to say what it does for each. The example's measurements move under
the example. Expandable and tileable tags follow from the kind; the finite, infinite, full and
semi tiers stay.

A tileable door stores its tile's opening, volume and timings.

## 5. Tileable records

Done. *Smallest Tileable 1x3 Door* compares doors with a 1x3 tile by volume per tile. Every category
of a tileable door includes a tileable restriction, which keeps it out of size categories and winning
ranges. An exact opening filter finds tileable doors by their tile, and only together with a
tileable restriction. A tileable door doesn't compete until someone measures its tile.

## 6. Any opening has a page

Done. `/records/java/at/7x3?pattern=regular` names the category and opening, and redirects to the
record's page once Squid publishes it.

- `OpeningRecordService` works the answer out on request: the holder, the runner-up, the openings one
  block away and the records over many sizes that include it.
- Without a holder it says why: no known door reaches the opening, one might but its limits aren't
  known, or one does but its volume or timings aren't known.
- Following saves the record, up to 20 a day for each account, since every rebuild computes it again.
- The records list filtered to one opening ends with the records nobody has saved there.
- A saved record measures the expandable doors it compares at its own opening.
- Search engines don't index these pages.

## 7. Builds

Done. A door of more than one size is never shown by its example's measurements.

| Place | Expandable | Tileable |
| --- | --- | --- |
| Row and card | `2 wide and up · 40+20w blocks` | `1×3 tiles · 24 blocks each` |
| List filtered to 5×3 | `At 5×3: 140 blocks` | Not listed |
| Build page | Supported openings, an opening picker, formulas, then the example | Tile, then the example |
| Photo caption | `Shown at 5×3` | `Shown with 5 tiles` |

- The picker is a GET form, so the opening stays in the URL. It starts at the opening the visitor
  came from, then the example's, then the smallest the door supports, since most doors have no
  example opening. When several variants fit, it uses the smallest.
- Opening filters match any supported opening. Volume and time filters, sorts and the record chart
  use the filter's one opening; without one, expandable doors sort last. A door's openings
  and a filter's are both grids, so `wide` or `100+x90+` is answered by their overlap, not a search.
  Only doors with an extra condition, or two parameters on one side, have their smallest openings tried.
- The "Door sizes" tab in `/review` lists doors that lack a tile, a usable opening formula, a volume or
  their size limits, in that order. It stays out of the count of reviews due.
- Discord build cards follow the same order: supported openings, formulas, then the example.

## Order

Each section can ship on its own, except that 3 needs 2 and 5 needs 4. Sections 1 to 3 use the
current model and give expandable doors their records first.
