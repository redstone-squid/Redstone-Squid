# How Squid UI paginates a document

Use `ui.paginated(..., key="results")` for a region that can turn pages
independently. Give its children stable keys so the reader can return to
the same item after an edit. The [screen lifecycle](../../../public/squid-ui-architecture.md)
explains when a plan becomes visible.

- [How the planner chooses a layout](03-joint-search.md) covers ranking,
  page breaks, and failed searches.
- [Target limits](06-target-coverage.md) explains what fits on each surface
  and how to add a native widget.
- [Pagination ownership](../pagination-ownership.md) covers navigation,
  deleted items and selection across pages.
- [Page turn measurements](05-reuse-performance.md) compare a fresh search
  with hints and reuse of a delivered layout.

## Why the planner needs the original content

Three experiments shaped the design. These were deliberately small limits
on the old planners.

**Alternatives.** With space for one Slack block, a two-paragraph description
of a 10 by 5 build lost its width. Compiling through HTML had already discarded
the author's compact version, “10 × 5 blocks”. Discord could choose that
version, but its strict mode rejected the change of format. Each target now
offers choices while the planner still has the original content. Strict mode
allows an equivalent presentation and rejects a declared loss.

**Tables.** Given three columns and three data rows, the old Slack renderer
showed two columns and two rows under a two-column, three-row limit. The
header took the third row. Accessibility text still contained every cell,
so searching the serialized scene missed the loss. Check the visible cells
and their headings. The planner can try another presentation, such as a
labelled record for each row.

**Attachments.** Two Discord regions can reference the same file when only
one upload slot remains. Adding the two regions’ costs would reject the
layout. Replacing either file with a different one of the same size would
make it fail. Shared resources keep their identity through composition.

The [target tests](../../../../packages/squid-ui/tests/composition/test_composition_targets.py)
exercise the table and attachment cases. The original probes and API sketches
are in Git at `d31455fea` under this directory.
