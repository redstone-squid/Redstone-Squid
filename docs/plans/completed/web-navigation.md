# Website navigation

Finished on 2026-12-25. Visitors keep their place in a list, the search reaches every
page, and regulars have keys for both.

## Rules

- Everything a key does is also a visible link or button, or an entry in the search.
- Links stay ordinary links. Without JavaScript, pages work as before.
- Keys act on what the page already shows, so permissions and translated labels have one source.
- No key approves, rejects, votes, deletes or submits a review. `v` and `d` only move focus.

## Place in a list

Following an item's link inside a `data-list` region saves that page of results in
`sessionStorage`. The item's page then shows Back to list, Previous, Next and, when the total is
known, "4 of 24". Direct visits and new tabs show nothing. It covers builds, creators,
favourites, records, search, collections and the Builds review queue.

- At either end, the next page of results is fetched to find its nearest item. If that fails, the
  link opens that page of results.
- Back uses browser history when the list is the previous entry. Otherwise it opens the list and
  focuses the last item viewed.
- `public/list-position.js` runs before the first paint, so nothing moves when the controls appear.
- Switching language drops the controls, because the saved addresses are in the old language.
- After a review decision the reviewer stays on the submission, to see the outcome.

## Search

`Ctrl+K` focuses the header's search field, which shows its results below it. When the field is
hidden or scrolled away, the same search opens in a dialog, as it does from the search icon on
narrower screens. Enter always opens the full results, except that `#1234` opens that build.
Escape goes back to where the visitor was. The field is a plain form, so it works before its
script loads. It lists recent builds and records, what this page's keys do, and every page the visitor can
open. Recent pages are public ones only, kept in `localStorage`.
Signing out clears them and the saved list.

## Keys

| Keys                         | Action                                                          |
| ---------------------------- | --------------------------------------------------------------- |
| `Ctrl+K` / `⌘K`              | Search the site                                                 |
| `/`                          | Focus this page's search, or search the site                    |
| `?`                          | List the keys that work here                                    |
| `g` then `h` `b` `r` `t`     | Home, builds, records, patterns                                 |
| `g` then `n` `f` `c` `m` `q` | Notifications, favourites, collections, my builds, review queue |
| `j` `k`                      | Next and previous item in a list                                |
| `[` `]`                      | Previous and next item, or page of results on a listing         |
| `u`                          | Back to the list, or the parent breadcrumb                      |
| `e` `s` `c`                  | Edit, favourite, add to collection                              |
| `v` `d`                      | Focus the vote and the decision on a submission                 |

To add a key, put `data-hotkey` on the element, or `hotkey` on a menu item. The search and the
`?` list pick it up. `src/layouts/commands.ts` holds the pages and their `g` keys.

Pausing after `g` lists every destination, rather than marking nav links, since most of them sit
inside closed menus. Single-letter keys can be turned off in Preferences or, without an account,
in the `?` dialog, as WCAG 2.1.4 requires. They leave out `aria-keyshortcuts`, which would be
wrong for people who turned them off.

## Not planned

- `Alt` shortcuts: they clash with browser menus and type characters on macOS.
- Custom key bindings: too much to maintain for the few people who would use them.
- Opening the next submission automatically after a decision: it hides the outcome.
- Infinite scrolling or client-side routing: pages already have addresses and load quickly.
