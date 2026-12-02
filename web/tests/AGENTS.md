# Tests

- `tests/unit`: Vitest in jsdom with shared Svelte cleanup. See
  [autocomplete](unit/autocomplete.test.ts) for keyboard behavior and
  [API errors](unit/server-api.test.ts) for HTTP contracts with MSW.
- `tests/e2e`: Playwright against the built site and the fixture API in `tests/fixtures/api.ts`.
  Follow [record details](e2e/records.spec.ts) for visible page content and HTTP contracts.
  Remove a route from the placeholder matrix when its page ships.
- `tests/review`: axe, overflow, alignment, and recorded workflows of the design-system workbench. CI
  also compares its screenshots with master's and reports differences without failing.
- Use `@tests/` for imports of shared test support. Browser specs import `test` and
  `expect` from `@tests/support/test`. A test fails on any console error, and
  `await expect(page).toPassAxe()` runs axe; `toHaveAlignedControls()` fails when controls
  side by side start at different heights. Server ports and environment live in
  `tests/support/servers.ts`. Local runs reuse servers already on those ports, which may be
  another worktree's stale build; set `TEST_APP_PORT` and `TEST_API_PORT` to run apart.

- Name the regression each test catches. Prefer one case at the cheapest layer that can
  observe it. Add a second layer when it covers a distinct risk such as hydration, browser
  focus, or the HTTP response. Check for an existing case before adding one.
- Query by role and accessible name. Use generated catalogue messages with an explicit
  locale in Playwright. Assert errors on their fields and feedback in the status region.
  Keep literal expectations for fixture data, public URLs, and translation output.
- Assert the effect of the action. A deadline should abort a pending request. A keyboard
  interaction should move focus or select a value. Use fake timers for debounce and wait
  for observable changes in browser tests.
- Remove assertions that only pin incidental markup, class lists, or internal ordering.
  Keep those details where they are the contract under test. When a helper's only callers
  are its tests, check whether the code and its tests can both go.
- Keep actions and outcomes visible in the spec. Use fixtures for shared setup and
  extract a helper when repeated setup obscures the test. Comment on timing or browser
  constraints a reader would otherwise have to reconstruct.
