# Discord commands and screens

## Add a command

Follow [SettingsCog](../squid/bot/settings/cog.py). Declare the command with
`@sd.command`, give its name, description and options [translation IDs](i18n.md),
and choose who can see the reply. Keep permission checks and business rules in
core. A hidden command can still be invoked.

To tell readers to run a command, put `request.mention("submit")` in the text, or
`self.mention(...)` inside a screen. Discord shows a mention that fills in the command when clicked. Until the bot knows the
command's ID, which it fetches when ready, the mention shows the name as code.

To let `/add` or `/compare` act on an open screen, implement `command_input(command)` and
return an `sd.CommandInput` for [`ADD` or `COMPARE`](../squid/bot/navigation/screen_input.py).
The build editors take catalogue choices and credits from `/add`, and build records take a
build from `/compare`.

Discord limits how many message menus a bot can have. To act on a message, give the cog a
`message_actions` method, which adds buttons to [**Squid actions**](../squid/bot/message_actions.py).

Register the cog in `setup`. For a new extension, add its module to
[`EXTENSIONS`](../squid/bot/app.py). Mount [addressable destinations](#addressable-destinations)
in setup and unmount them in teardown. Run `just test tests/unit/bot/test_extension_loading.py`
to check registration and command metadata.

## Build and preview a screen

Sketch what the reader sees from top to bottom. In a draft, show the missing
answer and the control that fixes it together. Check the rows with a full page,
the longest labels and the actions each person can use.

Run `just dev-bot DraftEditorScreen` and open [the preview](http://127.0.0.1:8003).
Try following a control across a page turn.

1. Open **Files and sharing** and select **door-2.png**. Click **Pick** and
   then **Remove** to inspect the button without removing the file.
2. Click **Next**. The inspector remembers the selection. Follow **Inspect step**
   to see the last delivery with that button. Compare **Before** and **After**,
   then **Return to live** or **Resume here** to try a different action.
3. Use **State** for changed fields, **Layout** for limits and **Details** for
   selectors and the Discord payload. **Compare** pins the current run. Try
   another language or expand translated text under **Scenario**.

Reloading replays the steps against fresh fixtures and restores unfinished
form inputs in this tab. **Restart** clears the run. **Save recording** includes
submitted values, so use sample data. **Open file** can replay a recording or
inspect a redacted, read-only snapshot exported from Discord.

Register new fixtures in [SCREENS](../scripts/ui_scenarios.py). Give each
session fresh data. Live pattern search, file uploads and Discord entity
pickers need the Discord client.

For static snapshots, run the command below and open `ui-gallery/index.html`.
Choose **Follow a test in render order** to see actions and redraws.
The recorder observes staged messages. Calling `screen.render()` directly
bypasses it. A run with no captures keeps the last gallery.

```sh
just ui-gallery tests/unit/bot/test_components_v2_ui.py -k build_editor
```

## Catalogue names

A build has a catalogue name, which says what it is, and may have a creator's name, which says
which one it is. The subject of the screen decides which leads. `build_label(build)` names a
build by its creator's name when that adds anything, else its catalogue name, and adds the review
prefix and AI marker. Use `formal=True` for a detail heading. On screens about builds, such as
lists and the build card, put `build_subtitle(build)` on the next line. Record rows lead with
the record's `catalogue_name.inline` and name holders by `build_label` alone.

For example, **Smallest Observerless 2x2 Door (Not Directional)** has the formal
first line **Smallest 2x2 Door** and second line **Observerless Not Directional**.

## Screen frame

Most screens render a [`ScreenFrame`](../squid/bot/frame.py). It puts the
heading and intro first, then the body, usually `widgets.Tabs` holding nested
tabs or a `widgets.Browser`. Edit controls, a note and the screen's own actions
follow. Leave `body` as `None` while loading. Pass `undo=True` only for editors
that stage changes.

A screen with drill-downs keeps one `widgets.Navigation` and provides it as
`widgets.navigation.current` in its render. Every `Browser` below then records
its opened item there, and the frame shows one Back, last in the final row, for
the innermost step on the selected tab. Each tab remembers its own steps. Create
Browsers, Tabs and detail components once, or the steps are lost. The [access screen](../squid/bot/access/screen.py) nests a
role's subtabs inside a Browser this way.

Load what a screen lists with one `@ui.resource`, and pass Browsers and Tabs a function
that reads its `latest_value`. They follow each reload and keep the open item, page and
tab. Return the data and its revision together, so a failed reload can't mix old rows with
a new revision. Give `EditController` the resource's `reload`. The
[tag library](../squid/bot/tags_view.py) shows all of this.

Ask before a destructive or moderation change with `Confirmation.ask`, and pass
its `pending` question as the frame's `interrupt`. The question replaces the
screen until it is answered. Give `requires` so confirming rechecks the
permission. Put the consequence, such as "This cannot be undone", in `note`.
The [starboard settings](../squid/bot/starboard/screen.py) show both.

## Replies to a press

Send a message with `event.notice` only when it says something the screen doesn't: a refusal, a
partial failure, a queued job, or a change the reader can't see. After a save the updated screen
is the confirmation.

A button on a private prompt outside a screen, such as **Withdraw vote** under **My vote**, ends the prompt.
Show its outcome with `request.replace(...)`, or call `request.dismiss()` when the reader can
already see the result elsewhere. `request.respond` would leave the old prompt and its buttons behind.

## Where a button goes

`ui.action` takes either a method of the screen or an endpoint.

```python
ui.action(tr(t"... = Refresh"), self._refresh)
ui.action(tr(t"... = Edit"), edit_build.bind(build_id=12))
```

Pass a method when the press changes this screen. It can use the screen's state, and stops working
with it. Pass an endpoint when the press goes somewhere else or the button must outlive the screen,
as on posted cards. It knows only its arguments, so it checks permission on every press. When a
screen times out or the bot restarts, its endpoint buttons keep working and the rest are disabled.

An endpoint opens its screen in a new message. When the reader is moving on rather than opening
something to use alongside, such as **Account** in personal settings or **Reopen draft** on a closed
panel, pass `in_place=True` to `ui.action`. The new screen then replaces the private message the
button was on. On a message others can see it still opens separately, and text replies always do.
The old screen's unsaved state is lost, so leave `in_place` off while there is any.

## When a screen expires

A screen opened from an address ends with **Continue** once it times out or the bot restarts. The
button reopens that address. Override `resume_at()` to follow the reader to another tab or item, as
the [account workspace](../squid/bot/accounts/workspace.py) does, or return `None` once there is
nothing to go back to, such as after a report is sent. An editor should say what happened to unsaved
changes instead: check `self.expired` in `render()` and offer its own way back. The build editor
[stores its changes](../squid/bot/submission/ui/staged_edits.py) for a week and restores them when reopened.

Button IDs are too short for a search, so the catalogue stores its
[position](../squid/core/search/application/positions.py) for a week and links to that.

## Rows of controls

Each select menu takes a row. Use `action_row()` for up to five visible buttons
and sibling rows to separate steps. A form trigger shows its label on a button
and opens the fields when pressed.

| Layout | Visible button rows |
| --- | --- |
| `ui.stack(ui.action_row(edit_form), ui.action_row(preview, cancel))` | `[Edit]`<br>`[Preview] [Cancel]` |
| `ui.action_row(edit_form, preview, cancel)` | `[Edit] [Preview] [Cancel]` |

Use `actions(..., overflow="wrap")` for more than one row or
`actions(..., overflow="menu")` to let eligible commands fold into a select menu.
Pass less common commands as `more=(...)` to keep them behind a "…" button at the end of the row,
and wrap related ones in `ui.action_group(...)` to separate them in the menu.
The menu costs as many components as the buttons, so it tidies a screen but does not help it fit.

To offer the rest of something that was cut to fit, give it a `ref` and read `ctx.plan[ref].shortened` in a
[`ui.context`](plans/completed/layout-introspection/README.md#contextual-api), as
[poll cards](../squid/bot/voting/rendering.py) do for **See all voters**.

- End a screen with one row of controls. Put the main action first, then secondary actions such
  as Undo, and the action that leaves the screen, such as Cancel or Back, last.
- Put a note about the main action, such as "Publishing is final", just above that last row.
- Use `ui.divider()` where a card changes purpose, such as from a poll's results to voting on it.
  Headings already separate sections, and list rows need nothing between them.
  `ScreenFrame` adds its own above the edit controls, note and actions.
- Previous and Next keep their left-to-right order, because they mirror the direction they move.

## Emoji

Text is Discord's Markdown, so CommonMark-only syntax such as tables shows as written. Use
`ui.note` for small print; it marks every line.
Inside one block, such as a list entry, `ui.subtext` puts small lines under the main one.
`ui.underline` marks words where bold already means something else. Targets without
underline show italics. `ui.strikethrough` marks superseded values, such as a beaten time.
`ui.spoiler` hides text; targets that cannot hide it refuse it.
`ui.colored` colours part of a `ui.code` block, the only place Discord can. Some phones show no
colour, so never let it carry the meaning alone.

Build Discord markup with the text model, never by hand: a `<t:…>` string passed through `md` or
`Text` arrives escaped. Use `timestamp_text` for times, `mention` for users, roles and channels, and
the command tree's `mention` for slash commands.

Show an outcome with `ui.status(text, tone=...)`, which adds its own marker. Inside a longer line,
use `tone.status_marker`. Keep markers out of translated text.

Controls accept `emoji=`. Use one to tell apart options people scan, such as build kinds, or to
point out a distinctive action, such as Download. Skip it on common actions like Save and Cancel.

## Availability and paging

- Disable Submit while a required answer is missing. Hide actions the reader
  cannot use here, such as toggles with no selection.
- Editors keep Undo and Redo in place, disabled while there is nothing to reverse.
  Put them in an editor message's last row, before Done. A screen that is not an
  editor, such as a build card, shows them only after a reversible action. Settings save immediately.
  Offer `EditController.refresh_controls()` if a refresh fails. Show each value once.
- Keep Previous and Next in place at either end of the list and hide both for
  a single page. When rows carry their own buttons, pass them to the browse
  controls' `paginated(*rows)` so the row also shows the page position. Set `chronology=ui.sources.Chronology.NEWEST_FIRST` or
  `OLDEST_FIRST` only when the query sorts by time. The labels become Newer and Older.

## Keeping screens within Discord limits

`stage()` checks limits after presentation and each interaction. Inspect the
preview's budget and payload when a crowded screen fails.

| Need | Use |
| --- | --- |
| Two equivalent layouts | `ui.fallback(primary, compact)`. Keep every necessary action reachable. |
| Page a long document | `Document(..., key="screen")`. Allow room for navigation. |
| Several independent pagers | `ui.paginated` regions. Keep item actions with their item and screen actions outside the list. Legacy fitters cannot mix root and local pages. |
| Show both parts at once | `ResponseSpec(max_messages=2)` allows a follow-up when needed. Durable sessions restore only the first message. |
| Keep a heading with its content | Call `.keep_with_next()` on the heading. |

## Addressable destinations

Declare screen openings and persistent actions on a module-local `router = AppRoutes()`.
Both use `@router.route(path)`, receive an `AppRequest`, and return a
`Screen`, a `Response`, or `None` after handling the request themselves.
Screen classmethods inherit their screen’s response policy. Standalone actions can
supply `policy=ResponseSpec(...)` on the decorator. Screens can set an instance's
`session_key` to override the key derived from their session policy.

```python
@router.route("/builds/{build_id}")
@classmethod
async def open_detail(cls, request: AppRequest, build_id: int) -> Self: ...
```

Names in `{braces}` are path parameters. Other parameters have defaults and appear
in the query string when changed. A named optional fragment parameter, such as
`@router.route("/account", fragment="tab")`, produces `/account#builds`. Integers
are positive IDs. Routes also accept booleans, UUIDs and string literals. Optional parameters default to `None`.

Name a screen's main endpoint `open`. Use a longer verb, such as `open_tag_builds`, when it has several,
and name standalone endpoints after what they do, such as `edit_build`.

Use the decorated method to open the screen directly or construct a link.

```python
await BuildBrowseScreen.open_detail(request, build_id=12)
address = BuildBrowseScreen.open_detail.address(build_id=12)  # /builds/12
destination = BuildBrowseScreen.open_detail.bind(build_id=12)  # for ui.action
router = request.client.ui_router
await router.dispatch(request, address)
```

Direct calls and address dispatch share middleware. Reload the resource and
check permissions on every request. Raise `ScreenUnavailable` for a localized
reply when the destination is unavailable.

Persistent button IDs have a 100-character limit including `ui:`. In extension
setup call `bot.ui_router.mount(__name__, *endpoints)`. In teardown call
`bot.ui_router.unmount(__name__)`. These registrations also serve `/open`.

Implement `ui.Focusable[Target]` to expose locations inside a screen.
For example, the account opener calls `focus(tab)` before delivery. The
workspace can remember the tab until loading finishes. It raises `ValueError`
for unavailable targets, which the opener translates to `ScreenUnavailable`.
