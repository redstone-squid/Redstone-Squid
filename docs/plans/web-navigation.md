# Website navigation

Make the website quick to move around: keep a visitor's place in a list, make the command
palette the way to reach anything, and give regulars keys for both.

Nothing here is built yet. No step needs an API change.

## Rules

- Everything a key does is also a visible link or button, or an entry in the palette.
- Links stay ordinary links. Without JavaScript, pages work as they do today.
- Keys act on what the page already shows, so permissions and translated labels have one source.
- No key approves, rejects, votes, deletes or submits. It can only focus the control.

## 1. Keep your place in a list

Opening a build from a filtered list shows, in the breadcrumb row:

    ‹ Previous   4 of 24   Next ›   Back to list

- **Saving the list.** Following a link inside a region marked `data-list` saves the list's
  address, its item links in reading order, its range and total, and the addresses of the
  adjacent pages in `sessionStorage`. Reading the DOM on click means filters that swap results
  in place need no extra work.
- **Showing it.** The controls appear only if the current page is in the saved list. Match the
  path without its locale, and keep each link's query, since records carry `?version=`.
  Direct visits and links opened in a new tab show nothing.
- **Page edges.** On the last item, fetch the next page of results and continue with its first
  item. If that fails, link to the page of results instead. Going back works the same way.
- **Position.** Show "4 of 24" when the total is known, and only Previous and Next for cursor
  listings. Grouped records count the links shown, not the categories.
- **Going back.** Use browser history when the list is the previous entry, which keeps its
  scroll position. Otherwise open the list and focus the item last viewed.
- **Layout.** Reserve the row on the server so nothing moves when the controls appear. Builds
  without a category and submissions have no breadcrumbs today, so they need the row too. On
  phones, show the arrows, the position and the back link.

Roll it out in this order:

1. Builds, including creator, tag and favourites pages.
2. Records, in the series, grid and table views.
3. Search results and collections. Skip entries that are not builds or records.
4. The Builds review queue. Stay on the submission after a decision so the reviewer sees the
   outcome, with Next beside it.

Signing out clears the saved list.

## 2. Finish the command palette

Today it opens only with Ctrl+K or Cmd+K, and nothing on the page mentions it.

- **Make it visible.** Add a `Ctrl K` button inside the header search, or `⌘K` on a Mac. The
  search form keeps working as it does now. Where the header shows only a search icon, that
  icon opens the palette and still links to search without JavaScript.
- **Add the missing pages.** Notifications, favourites, collections, saved filters, requests,
  patterns, restrictions, tags, and Review for people who can open it. Move the list out of
  `CatalogueLayout.astro` into one registry that the `g` keys also use.
- **Add actions for this page.** List the elements marked `data-hotkey`, such as Edit and Add
  to collection, above the site pages.
- **Show recent pages.** Before the visitor types, list the last eight builds and records they
  opened. Keep them in `localStorage` and clear them on sign-out. Leave out drafts, submissions
  and review pages.
- **Open a build by number.** `#1234` offers that build first, since Discord and the site both
  name builds that way.

## 3. Keys

| Keys | Action |
|---|---|
| `Ctrl+K` / `⌘K` | Open the palette |
| `/` | Focus this page's search, or the header's |
| `?` | List the keys that work here |
| `g` then `h` `b` `r` `t` | Home, builds, records, rules |
| `g` then `n` `f` `c` `m` `q` | Notifications, favourites, collections, my builds, review queue |
| `[` `]` | Previous and next item, or page of results on a listing |
| `u` | Back to the list, or the parent breadcrumb |
| `e` `s` `c` | Edit, favourite, add to collection |

- **Declaring a key.** `Button`, `Link` and `MenuItem` take a `hotkey`, rendered as
  `data-hotkey` and, for single keys, `aria-keyshortcuts`. Pressing it clicks the element. A key
  must be unique on its page: on a record page, `e` and `s` belong to the sole holder and `c`
  to the record.
- **Hints.** Pausing after `g` shows each letter beside its destination. Button tooltips and
  palette entries show their keys.
- **When keys are ignored.** In text fields and rich text editors, while a dialog, menu or the
  image viewer is open, during IME input, and with Ctrl, Alt or Cmd held.
- **Turning them off.** Add a switch to Preferences, saved in a cookie through `/appearance`
  like the theme. WCAG 2.1.4 requires this for single-letter keys unless they can be remapped.
  Ctrl+K stays on.

## 4. Move through lists

- `j` and `k` move real focus between items in the `data-list` region, so Enter, Ctrl+Enter
  and screen readers behave normally. `Card` and `ListItem` already mark their main link;
  tables need the same mark.
- The first `j` starts at the first item on screen, or at the item last viewed.
- Start with the review queue, then builds and records. In grids, `j` and `k` follow reading
  order.
- On a submission, `v` focuses the vote and `d` the decision form. Enter or Space then acts.

## Code

- `src/ui/lib/hotkeys.ts`: the listener, which knows nothing about builds or records.
- `src/ui/lib/list-position.ts`: saves and reads the list, and finds its neighbours.
- `src/ui/navigation/ListPosition.svelte`: the controls, with a workbench story.
- `src/navigation/commands.ts`: site destinations, their keys and who can see them.

Shared page scripts may load 5 KiB at first and 7 KiB in total. Keep only the key listener
there. Load the `?` list and hints on demand, and the list script only on pages that use it.

## Checks

One browser spec covers: open a filtered build, go to the next one across a page edge, and
return to the same place; reach a page by palette and by `g`; keys do nothing in a text field
or when turned off. Walk through each finished step by keyboard, on a phone and in Chinese.

## Not planned

- `Alt` shortcuts: they clash with browser menus and type characters on macOS.
- Custom key bindings: too much to maintain for the few people who would use them.
- Opening the next submission automatically after a decision: it hides the outcome.
- Infinite scrolling or client-side routing: pages already have addresses and load quickly.
