# Website

The public catalogue: Astro renders every page on the server, Svelte islands add interaction,
and data comes from the Python API through an SDK generated from `../contracts/openapi.json`
(`bun run sdk:generate`). Use bun for every command. If a page needs an API change, stop and
tell the user instead of working around it.

## Layout

- `src/pages`: routes. Load data in frontmatter, set the status, pass plain props down.
  `src/pages/records/` is the reference screen.
- `src/features/<area>`: components and browser logic for one area. Pages load their data;
  only hydrated islands and page scripts call the API or post forms. They never read
  `Astro.locals`. `features/catalogue` has a folder per subject; what several share, such as
  links and measurements, sits at its root.
- `src/ui`: the design system, which knows nothing about builds, records or the API. See its
  README before writing a component; a new one needs two real users and a workbench story.
- `src/layouts`, `src/server` (server only), `src/navigation`, `src/locales`,
  `src/api-client`, `src/workbench` (`/design-system`), `src/generated` (`*.gen.ts`, never
  edited by hand).

Workbench stories (`src/workbench/stories`, served at `/design-system`) show every `src/ui` and
feature component, but not whole pages; see those with `bun run dev:fixtures`. When you change
a component's props, states or look, check its story and decide whether it should show the
change.

ESLint enforces which layer may import which (`scripts/lint/`); when it blocks you, move the
code to the right layer. Import across directories with `@/`.

## Requests

- Middleware sets `Astro.locals` (locale, theme, config, `api`, and `session` when a session
  cookie is sent, which makes the response private). Protected pages call
  `requireSession(Astro)`.
- Every route exists once, unprefixed: middleware rewrites `/zh-cn/...`. Never add a locale
  directory or read the locale from the URL. `Astro.url` is unprefixed, so links built from it
  go through `localizePath`; links back to the current page use `Astro.locals.requestedPath`.
- Declare paths and query fields with `defineRoute` or `defineDynamicRoute`. Keep shared
  destinations in `src/navigation` and feature rules beside the feature. Use `read` for query
  fields, `href` for new links, and `at(url)` for current-page links and forms. A destination
  can project named `NavigationContext` values into its query. Use `from` when a redirect or
  related page needs the source query. Listings use `readPageAddress` and `pageHref` or
  `pageLinks` from `src/server/pagination.ts` and mark pages after the first `noindex`.
- When a page moves, add `old → new` to `src/server/redirects.ts`. Old query fields may break for now.

## JavaScript

Almost every visitor has JavaScript, so design for them first: acting on a page must not jump
to another page or lose the visitor's place. Build that from native elements (`<a>`, `<form>`,
`<details>`), so content, links, pagination, filtered URLs and forms also work from the
server-rendered HTML. Every action must work without JavaScript, but hide controls that only
that case needs, such as a Save button beside a switch that saves itself, with
`not-noscript:hidden`. The shared upgrades in `src/layouts/navigation.ts` need no island:

- A form that posts to its own page submits in the background and the page updates in place,
  keeping unsaved edits in its other forms. Handle the POST as usual, with a redirect or a
  rendered error. Mark the notice of what it did `outcome`, which shows it as a toast; keep
  other notices for facts about the page.
- A short form with its own page opens in a dialog from a link marked `data-form-dialog`
  (`formDialog` on a `Menu` item). Don't send visitors to such a page from an unmarked link.
- An action that needs a second look asks in a `ConfirmForm` dialog, whose link leads to the
  same question in the page without JavaScript.
- Links and GET forms that show another view of the same page swap it when inside
  `data-in-place`, as `SegmentedControl` and `ResultsToolbar` are.

These replace `<main>`, so a page script must listen on `document` or run again on
`astro:after-swap`. Hydrate an island when an action should show its result before the server
answers. Only a page, never a component, may add a `<noscript>`.

Each active filter shows a link that removes it. Listing filters follow one rule. Hydrated, a
change applies at once and the results update in place (`FilterBar`, `lib/page-swap`); typed
text applies on Enter or blur, never on a timer.
Answering a panel's only question closes it; changes in one open panel share one history
entry. A pill stays in place when the other filters leave it nothing to choose: it looks muted
but still opens and says why. Short fixed lists disable options that would match nothing; long
lists such as creators leave them out.

## Styling and security

- Tailwind utilities with theme tokens only (`src/ui/themes.css`, `app.css`); pages have no
  classes. Components have no outer margins; parents space them with `Layout` and `Section`.
- A state shown only by background or border color also needs `forced-highlight`.
- View-transition names must be unique on a page, so name listing cards after their item.
- The CSP bans inline event attributes, and Svelte renders `onload`/`onerror` as one: use an
  attachment. Astro's `ClientRouter` is unsupported under it. `bun run dev` skips the CSP;
  browser tests fail on any violation.
- Pages use device fonts. After changes that affect page weight, run `bun run check:bundle`
  on a production build. Leave Lighthouse to CI.

## Libraries

Use these before writing your own, and ask before adding one that overlaps:
bits-ui (primitives, wrapped in `src/ui`), zod (untrusted data), es-toolkit (utilities), runed
(Svelte state helpers), @lucide/svelte (icons), class-variance-authority (variants),
@tanstack/svelte-query (island fetching), @tanstack/svelte-table and layerchart (wrapped in
`src/ui`), temporal-polyfill (date arithmetic), shiki (via `content/CodeBlock`), photoswipe
(via `data/Gallery`), msw (API mocks in unit tests). Cookies go through
`src/server/cookies.ts`.

## Text

- Every visible string lives in `src/locales/<locale>/messages.ftl`, with kebab-case IDs
  prefixed by area. Dev, checks, tests and builds generate ignored TypeScript modules.
  Run `bun run i18n:generate` after edits while the server is running.
  Format numbers and dates in the message. Pick messages by value with a map checked against the union type, never by building
  an ID.
- Domain labels (criteria, kinds, statuses) come from `squid/core/vocabulary.py` via
  `just export-vocabulary`, as functions in `vocabulary.gen.ts`.
- Keep IDs for copy edits. Change the ID when the meaning or required arguments change.
  Missing translations fall back to English. Translated messages must use the same variables.
  `/en-xa` shows the pseudo-locale.
- Write subtitles and workbench descriptions only when they help the reader.
- People miss hidden help (GOV.UK's research), so text needed to act or that warns of a
  consequence stays inline as a `hint`; only background goes behind an (i) (`help`).

Code comments follow [TSDoc and comments](code-documentation-style.md); tests follow
[tests/AGENTS.md](tests/AGENTS.md).

## Checks

Install with `bun install --frozen-lockfile`. Pre-commit runs `bun fmt` and CI runs
`bun run lint`. Run `bun run lint`, `bun run check` and the relevant `bun run test` files;
run `bun run build` before the relevant Playwright specs
(`bunx playwright test tests/e2e/<spec> --project=chromium-desktop`), and
`bun run test:review -- --grep <group>` when a change could affect accessibility or layout.
Leave the full e2e suite to CI.
