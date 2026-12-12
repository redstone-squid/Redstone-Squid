# Bot screen conventions

Start with the task the reader opened the message to do. For example, someone finishing a
draft needs to see which required answer is missing and how to edit it. Sketch the message
top to bottom, then compare the sketch with the rendered state in `ui-gallery/index.html`.
Run `just ui-gallery tests/unit/bot/submission/test_build_edit.py` for the build editor, or
substitute the test file for your screen. In the gallery, choose **Follow a test in render order**
to trace an interaction across messages. Check which person sees each instruction, what they can
press, and where the result appears. The trace includes dispatched controls and modal labels. A test that sets state directly can skip steps a user would take.

## Catalogue names

A build has a catalogue name, which says what it is, and may have a creator's name, which says
which one it is. The subject of the screen decides which leads. `build_label(build)` names a
build by its creator's name when that adds anything, else its catalogue name, and adds the review
prefix and AI marker. Use `formal=True` for a detail heading. On screens about builds, such as
lists and the build card, put `build_subtitle(build)` on the next line. Record rows lead with
the record's `catalogue_name.inline` and name holders by `build_label` alone.

For example, **Smallest Observerless 2x2 Door (Not Directional)** has the formal
first line **Smallest 2x2 Door** and second line **Observerless Not Directional**.

## Rows of controls

Each select menu takes a row. Use `action_row()` for up to five visible buttons
and sibling rows to separate steps. A form trigger shows its label on a button
and opens the fields when pressed.

| Layout | Visible button rows |
| --- | --- |
| `sl.stack(sl.action_row(edit_form), sl.action_row(preview, cancel))` | `[Edit]`<br>`[Preview] [Cancel]` |
| `sl.action_row(edit_form, preview, cancel)` | `[Edit] [Preview] [Cancel]` |

Use `actions(..., overflow="wrap")` for more than one row or
`actions(..., overflow="menu")` to let eligible commands fold into a select menu.

- End a screen with one row of controls. Put the main action first, then secondary actions such
  as Undo, and the action that leaves the screen, such as Cancel or Back, last.
- Put a note about the main action, such as "Publishing is final", just above that last row.
- Previous and Next keep their left-to-right order, because they mirror the direction they move.

## Hidden and greyed-out controls

- Grey out a control the reader can enable on this screen: Submit before the required fields are
  filled, or an action on selected items before anything is selected. The greyed button tells the
  reader what the screen can do next.
- Hide a control nothing on the screen can enable: actions on an empty list, Undo with nothing to
  undo, or Redo before anything has been undone.
- Keep paging controls in place, greyed out, at either end of a list, so they do not move under
  the reader's pointer. Leave them out when there is only one page.
- Never show a toggle that is greyed out with a made-up state. If it needs a selection to mean
  anything, hide it until something is selected.

## Settings and editors

- Settings screens, such as notifications or server settings, have no Undo or Redo: changing a
  setting back reverses it. They render `EditController.refresh_controls()` so the reader can
  reload after a failed refresh.
- Editors that change several fields before saving, such as the build editor or the poll wizard,
  keep Undo and Redo.
- Show each value once. When a toggle shows a setting's state, do not repeat it in the summary.

## Paging labels

Browsers say Previous and Next. Pass `chronology=sl.sources.Chronology.NEWEST_FIRST` (or
`OLDEST_FIRST`) only for lists sorted by time; they then say Newer and Older, pointing the way each
step really goes. Check the query's sort order before declaring it.

## Keeping screens within Discord limits

Test the crowded states, not just the first render: full result pages, detailed cards,
all permission-dependent actions, every tab, and the messages shown after form submission.
`stage()` checks message limits after presentation and interactions, and raises layout
failures even when the application's error policy reports them successfully.

Choose overflow behavior where you compose the screen:

- Put help or detailed content in a separate view when it competes with a browser for space.
  Preserve the browser state so returning does not repeat the query.
- Use `sl.fallback(primary, compact)` for equivalent authored representations. The planner
  selects the compact form under pressure. Keep necessary information and actions reachable;
  a fallback is a complete replacement, not permission to silently discard content.
- Return `Document(..., key="screen")` for standalone content that can span message pages.
  Navigation consumes budget too. Shared root pages can contain local pagers with independent
  positions. Layouts still using a legacy fitter cannot combine root and local pages.
- Set `ResponseSpec(max_messages=2)` when a screen's parts should all stay visible and no
  single message holds them. The screen is continued in a follow-up message, preferably
  between top-level nodes, otherwise inside stacks, components, and fixed-group lists; it
  stays one message while it fits. Spreading comes before shortening or omitting content.
  Call `.keep_with_next()` on a node to keep it in the same message as the node after it,
  such as a Back button and the content it closes. Prefer this to paging for short
  interactive sessions, and keep the default of 1 for durable sessions, which restore only
  the first message.

Search help demonstrates a structured reference with a compact text alternative. Test that
both representations preserve the content, that the preferred form wins when it fits, and
that exhausting every alternative produces a useful failure. Layout error reports include
screen and action identities plus budget metadata without copying rendered content.

For multiple simultaneously visible pagers, use `sl.paginated` and let the joint
allocator account for their worst-page costs. Keep screen-wide actions in the
outer region's header or footer; keep item actions inside an unbreakable group
with their item. Legacy keyed
`Document` root pagination retains its existing restriction on local pagers;
a tree of regions supplies the joint alternative.

## Addressable destinations

Declare screen openings and persistent actions on a module-local `router = AppRoutes()`.
Both use `@router.route(path)`, receive an `AppRequest`, and return either a
`Screen`, a `Response`, or `None` after handling the request themselves.
Screen classmethods inherit their screen's response policy; standalone actions can
supply `policy=ResponseSpec(...)` on the decorator. Screens can set an instance's
`session_key` to override the key derived from their session policy.

```python
@router.route("/builds/{build_id}")
@classmethod
async def open_detail(cls, request: AppRequest, build_id: int) -> Self: ...
```

Names in `{braces}` are path parameters. Other parameters have defaults and appear
in the query string when changed. A named optional fragment parameter, such as
`@router.route("/account", fragment="tab")`, produces `/account#credits`. Integers
are positive IDs; booleans, UUIDs, string Literals, and optional forms are supported. Optional parameters default to `None`.

The decorated attribute is a typed endpoint handle:

```python
await BuildBrowseScreen.open_detail(request, build_id=12)
address = BuildBrowseScreen.open_detail.address(build_id=12)  # /builds/12
custom_id = BuildBrowseScreen.open_detail.custom_id(build_id=12)  # ui:/builds/12
router = request.client.ui_router
await router.dispatch(request, address)
```

Direct calls and address dispatch use the same middleware for authorization guards,
tracing, acknowledgement, and delivery. Handlers still check current permissions and
reload their resources; addresses carry no permission grants. `ScreenUnavailable`
produces a localized reply under the endpoint's policy.

Persistent buttons carry `ui:` followed by the canonical address, with a hard
100-character limit checked during construction. The Discord adapter strips the
prefix and invokes the same endpoint. There is no forwarding navigation route or
second screen registry. Session-bound callbacks keep their separate mount namespace.
Old colon-form IDs are not accepted by the application adapter.

At the end of extension setup, call `bot.ui_router.mount(__name__, *endpoints)`.
In teardown, call `bot.ui_router.unmount(__name__)`. Persistent buttons and `/open`
resolve addresses against the extensions currently loaded on that bot.

An item can implement `sl.Focusable[Target]` to expose public locations through
`focus_targets()` and reveal one with `focus(target)`. This capability is independent
of `Renderable` and does not move keyboard focus. The account opener calls `focus(tab)`;
the workspace selects a tab immediately or remembers it until loading. Later renders
preserve the user's selection, and another explicit focus call can change it. Unavailable
targets raise `ValueError`, which the account opener translates into `ScreenUnavailable`.
Focus changes presentation without firing action callbacks; the host delivers the render.
