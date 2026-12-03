import * as m from "@/locales/messages.gen";
import {
  buildKindLabel,
  openingShapeLabel,
  recordCriterionLabel,
  versionScopeLabel,
} from "@/locales/vocabulary.gen";
import { expect, test } from "@tests/support/test";

// Fixture records from tests/fixtures/api.ts.
const fastestDoor = "Fastest Smallest 5×5 seamless door";

/** The door opening filter's pill, whatever size it shows. */
const opening = new RegExp(`^${m.recordsFilterOpening("en")}`);

test("shows a record's classification and holders", async ({ page }) => {
  await page.goto("/records/java/11-fastest-smallest-observerless-5-5-seamless-door-directional");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(fastestDoor);
  await expect(page.getByText(versionScopeLabel("all_time", "en"))).toBeVisible();
  await expect(page.getByText("Observerless Directional", { exact: true })).toBeVisible();
  const holders = page.getByRole("heading", {
    level: 2,
    name: "Copper Bolt 5×5 · Copper Bolt",
    exact: true,
  });
  await holders.getByRole("link", { name: "Copper Bolt 5×5 · Copper Bolt", exact: true }).click();
  await expect(page).toHaveURL(/\/builds\/1$/);
});

test("shows the holder's only image when the build summary has no preview", async ({ page }) => {
  await page.goto("/records/java/33");
  await expect(page.getByRole("img", { name: "Door open" })).toBeVisible();
});

// Record 11's sole holder is build 1, which has two displayable images.
test("pages through the holder's images in the lightbox", async ({ page }) => {
  await page.goto("/records/java/11");
  const open = page.getByRole("link", { name: m.catalogueGalleryOpen("en") });
  await open.scrollIntoViewIfNeeded();
  await expect(page.locator("astro-island[ssr]").filter({ has: open })).toHaveCount(0);
  await open.click();
  const dialog = page.getByRole("dialog", {
    name: m.catalogueGalleryPosition({ current: 1, total: 2 }, "en"),
  });
  await dialog.getByRole("button", { name: m.commonNext("en") }).click();
  await expect(
    page.getByRole("dialog", { name: m.catalogueGalleryPosition({ current: 2, total: 2 }, "en") }),
  ).toBeVisible();
});

test("renders records in the visitor's locale", async ({ page }) => {
  await page.goto("/zh-cn/records/java/11");
  await expect(page.locator("html")).toHaveAttribute("lang", "zh-CN");
  await expect(page.getByText(versionScopeLabel("all_time", "zh-CN"))).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Copper Bolt 5×5 · Copper Bolt", exact: true }),
  ).toBeVisible();
  await expect(page).toPassAxe();
});

test("corrects a missing or stale slug or edition, keeping the locale and query", async ({
  page,
}) => {
  for (const path of [
    "/zh-cn/records/java/11",
    "/zh-cn/records/java/11-old-name",
    "/zh-cn/records/bedrock/11",
  ]) {
    await page.goto(`${path}?ref=x`);
    await expect(page).toHaveURL(
      /\/zh-cn\/records\/java\/11-fastest-smallest-observerless-5-5-seamless-door-directional\?ref=x$/,
    );
  }
});

test("answers 404 for a record or edition that does not exist", async ({ request }) => {
  for (const path of ["/records/java/9999", "/records/java/11abc", "/records/pocket"]) {
    expect((await request.get(path)).status()).toBe(404);
  }
});

test("opens the records section on Java and switches to Bedrock with the filters kept", async ({
  page,
}) => {
  await page.goto("/zh-cn/records");
  await expect(page).toHaveURL("/zh-cn/records/java");
  await page.getByRole("link", { name: new RegExp(buildKindLabel("extender", "zh-CN")) }).click();
  await page.getByRole("link", { name: m.recordsEditionBedrock("zh-CN") }).click();
  await expect(page).toHaveURL("/zh-cn/records/bedrock?kind=extender");
  await expect(page.getByText(m.recordsNoMatch("zh-CN"))).toBeVisible();
});

test("lists the door catalogue as series of its first criterion and switches to the grid", async ({
  page,
}) => {
  await page.goto("/records/java");
  // The fixture doors have no smallest record, so the series open on fastest.
  await expect(
    page.getByRole("button", {
      name: m.recordsCriterionCurrent({ criterion: recordCriterionLabel("fastest", "en") }, "en"),
    }),
  ).toBeVisible();
  const series = page.getByRole("region", { name: "Seamless door" });
  await expect(series.locator('a[href="/builds/1"]')).toBeVisible();
  await series.getByRole("link", { name: "5×5", exact: true }).click();
  await expect(page).toHaveURL(/\/records\/java\/44-fastest/);

  await page.goBack();
  await page.getByRole("link", { name: m.recordsViewGrid("en") }).click();
  await expect(page).toHaveURL("/records/java?view=grid");
  await expect(page.getByRole("table")).toBeVisible();
});

test("lists record categories with a cell per criterion", async ({ page }) => {
  await page.goto("/records/java?view=grid");
  await expect(page.getByRole("list", { name: m.recordsRecentChanges("en") })).toHaveCount(0);
  const table = page.getByRole("table");
  await expect(
    table.getByRole("columnheader", { name: recordCriterionLabel("fastest_smallest", "en") }),
  ).toBeVisible();
  const row = table.getByRole("row", { name: /5×5 seamless door/ });
  // Category names are not links; the cell links to its record and holder.
  await expect(row.getByRole("link", { name: /5×5 seamless door/ })).toHaveCount(0);
  await row.getByRole("link", { name: "12 gt", exact: true }).click();
  await expect(page).toHaveURL(/\/records\/java\/11-fastest-smallest/);
});

test("keeps stacked holders within the scrolling table on narrow screens", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto("/records/java?view=grid");
  const region = page.getByRole("region", { name: m.recordsTitle("en") });
  await expect(region.getByText("Space Builder", { exact: true }).first()).toBeAttached();
  expect(
    await region.evaluate((element) => element.scrollWidth - element.clientWidth),
  ).toBeGreaterThan(0);
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
    )
    .toBeLessThanOrEqual(0);
});

// Fetched rather than visited: browsers log a 404 document as a console error.
test("answers 404 past the last page and links back to it", async ({ request }) => {
  const response = await request.get("/records/java?kind=extender&page=3");
  expect(response.status()).toBe(404);
  const html = await response.text();
  expect(html).toContain(m.recordsPastEnd("en"));
  expect(html).toMatch(
    // Svelte puts hydration comments between the link and its text.
    new RegExp(
      `href="/records/java\\?kind=extender"[^>]*>(<!--[^>]*-->)*${m.recordsLastPage({ last: 1 }, "en")}<`,
    ),
  );
});

test("narrows records by kind, door size and version scope through links", async ({ page }) => {
  await page.goto("/zh-cn/records/java");
  await page
    .getByRole("button", { name: new RegExp(`^${m.recordsFilterOpening("zh-CN")}`) })
    .click();
  await page.getByRole("link", { name: "9×9", exact: true }).click();
  await expect(page).toHaveURL(
    "/zh-cn/records/java?min_width=9&max_width=9&min_height=9&max_height=9",
  );
  await expect(page.getByText(m.recordsNoMatch("zh-CN"))).toBeVisible();
  // The filter row and the empty state both offer it.
  await page
    .getByRole("link", { name: m.recordsClearFilters("zh-CN") })
    .first()
    .click();
  await expect(page).toHaveURL("/zh-cn/records/java");

  await page.getByRole("link", { name: new RegExp(buildKindLabel("extender", "zh-CN")) }).click();
  await expect(page).toHaveURL("/zh-cn/records/java?kind=extender");
  await expect(page.getByRole("link", { name: "9×9", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: versionScopeLabel("all_time", "zh-CN") }).click();
  await page.getByRole("link", { name: versionScopeLabel("up_to_date", "zh-CN") }).click();
  await expect(page).toHaveURL("/zh-cn/records/java?kind=extender&scope=up_to_date");
  await expect(page).toPassAxe();
});

test("opens a server alias or a fixed release from the versions menu", async ({ page }) => {
  await page.goto("/records/java");
  await page
    .getByRole("button", { name: versionScopeLabel("all_time", "en"), exact: true })
    .click();
  await page.getByRole("link", { name: /example-server/ }).click();
  await expect(page).toHaveURL("/records/java?scope=example-server");
  await page.getByRole("button", { name: "example-server", exact: true }).click();
  await page.getByRole("link", { name: "Java 1.21.6", exact: true }).click();
  await expect(page).toHaveURL("/records/java?scope=6");
});

test("narrows doors to a custom size range through the size panel", async ({ page }) => {
  const hydration = Promise.withResolvers<undefined>();
  await page.route("**/RecordFilters.*.js", async (route) => {
    await hydration.promise;
    await route.continue();
  });
  await page.goto("/records/java?tag=flush", { waitUntil: "commit" });
  // The pill's panel is a native popover, so it opens before the filters hydrate.
  const sizes = page.getByRole("button", { name: opening });
  await sizes.click();
  hydration.resolve(undefined);
  await expect(page.locator("astro-island[ssr]").filter({ has: sizes })).toHaveCount(0);
  const panel = page.getByRole("form", { name: m.doorSizeAll("en") });
  await expect(panel.getByRole("button", { name: m.doorSizeApply("en") })).toBeHidden();
  // A typed bound applies when the visitor moves on, here to the shape.
  await panel.getByRole("textbox", { name: m.doorSizeMinWidth("en") }).fill("6");
  await panel.getByRole("radio", { name: openingShapeLabel("square", "en") }).check();

  // The blank bounds are dropped from the address, and the panel stays open for more changes.
  await expect(page).toHaveURL("/records/java?tag=flush&min_width=6&shape=square");
  await expect(page.getByText(m.recordsNoMatch("en"))).toBeVisible();
  await expect(panel).toBeVisible();
  const size = m.doorSizeWithShape(
    {
      size: m.doorSizeArea({ width: "6+", height: m.doorSizeAnyAxis("en") }, "en"),
      shape: openingShapeLabel("square", "en"),
    },
    "en",
  );
  await expect(
    page.getByRole("button", { name: `${m.recordsFilterOpening("en")} ${size}` }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page).toPassAxe();

  // Both changes in the panel share one history entry.
  await page.goBack();
  await expect(page).toHaveURL("/records/java?tag=flush");
  await expect(page.getByText(m.recordsNoMatch("en"))).toBeHidden();
});

test("picks a door size by tapping the grid", async ({ page, isMobile }) => {
  test.skip(!isMobile, "Touch grids select one cell and leave dragging to page scrolling.");
  await page.goto("/records/java");
  await page.getByRole("button", { name: opening }).click();
  await page
    .getByRole("link", {
      name: m.doorSizeCell({ width: "5", height: "5", count: 1 }, "en"),
    })
    .tap();
  await expect(page).toHaveURL("/records/java?min_width=5&max_width=5&min_height=5&max_height=5");
});

test("picks a range of door sizes by dragging across the grid", async ({ page, isMobile }) => {
  test.skip(isMobile, "Touch dragging scrolls the page.");
  await page.goto("/records/java");
  // The size filter hydrates when the browser is idle; until then a drag follows a link.
  const sizes = page.getByRole("button", { name: opening });
  await expect(page.locator("astro-island[ssr]").filter({ has: sizes })).toHaveCount(0);
  await sizes.click();
  const cell = (size: number) =>
    page.getByRole("link", {
      name: m.doorSizeCell({ width: String(size), height: String(size), count: 1 }, "en"),
    });
  await cell(5).hover();
  // End past 9×9, the top-right corner: a drag that overshoots the grid stops at its edge.
  const end = await cell(9).boundingBox();
  await page.mouse.down();
  await page.mouse.move((end?.x ?? 0) + (end?.width ?? 0) + 40, (end?.y ?? 0) - 40, { steps: 5 });
  // While dragging, the readout counts the whole range rather than the hovered cell.
  const range = m.doorSizeArea({ width: "5–9", height: "5–9" }, "en");
  await expect(page.getByText(m.doorSizeSelection({ size: range, count: 2 }, "en"))).toBeVisible();
  await page.mouse.up();

  await expect(page).toHaveURL("/records/java?min_width=5&max_width=9&min_height=5&max_height=9");
});

test("narrows records to any of the patterns picked in the pattern filter", async ({ page }) => {
  await page.goto("/records/java");
  const patterns = page.getByRole("button", {
    name: new RegExp(`^${m.recordsFilterPattern("en")}`),
  });
  await expect(page.locator("astro-island[ssr]").filter({ has: patterns })).toHaveCount(0);
  await patterns.click();
  const panel = page.getByRole("form", { name: m.recordsFilterPattern("en") });
  await panel.getByRole("checkbox", { name: /^Funnel/ }).check();

  // Picking one of several applies at once and leaves the panel open for more picks.
  await expect(panel).toBeVisible();
  await expect(page).toHaveURL("/records/java?pattern=funnel");
  await page.keyboard.press("Escape");
  // The pill names the pattern, and its clear link lists every category again.
  await page
    .getByRole("link", {
      name: m.recordsFilterClear({ filter: m.recordsFilterPattern("en") }, "en"),
    })
    .click();
  await expect(page).toHaveURL("/records/java");
});

test("loads the holder preview on hover or focus and keeps the thumbnail link", async ({
  page,
  hasTouch,
}) => {
  test.skip(hasTouch, "Touchscreens navigate directly.");
  const medium = "https://media.fixture.invalid/medium.webp";
  const requests: string[] = [];
  page.on("request", (request) => requests.push(request.url()));
  await page.goto("/records/java?view=grid");
  const thumbnail = page
    .getByRole("table")
    .locator('a[href="/builds/1"]')
    .filter({
      has: page.locator('img[src$="/square.webp"]'),
    })
    .first();
  await expect(thumbnail).toBeVisible();
  expect(requests).not.toContain(medium);
  await thumbnail.hover();
  // Assert visibility, not :popover-open: a closed popover can still be painted.
  const preview = page.locator(`body > img[popover][src="${medium}"]`);
  await expect(preview).toBeVisible();
  await page.mouse.move(0, 0);
  await expect(preview).toBeHidden();

  await thumbnail.hover();
  await expect(preview).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(preview).toBeHidden();
  await page.mouse.move(0, 0);
  await thumbnail.focus();
  await thumbnail.press("Shift+Tab");
  await page.keyboard.press("Tab");
  await expect(thumbnail).toBeFocused();
  await expect(preview).toBeVisible();
  // Focus opened it with the pointer elsewhere, so no pointerleave will come.
  await page.mouse.move(10, 10);
  await expect(preview).toBeHidden();

  // The preview stays while the pointer moves onto it, and closes once it leaves both.
  await thumbnail.hover();
  await preview.hover();
  await expect(preview).toBeVisible();
  await page.mouse.move(0, 0);
  await expect(preview).toBeHidden();
  await expect(thumbnail).toBeFocused();

  await thumbnail.press("Enter");
  await expect(page).toHaveURL(/\/builds\/1$/);
});

test("opens a build with one tap on its holder thumbnail", async ({ page, hasTouch }) => {
  test.skip(!hasTouch, "Uses touch input.");
  await page.goto("/records/java?view=grid");
  const thumbnail = page
    .getByRole("table")
    .locator('a[href="/builds/1"]')
    .filter({
      has: page.locator('img[src$="/square.webp"]'),
    })
    .first();
  await thumbnail.tap();
  await expect(page).toHaveURL(/\/builds\/1$/);
});

test("shows who holds a smallest door record at other opening sizes", async ({ page }) => {
  // The old listing of every regional record now sends visitors to the catalogue.
  await page.goto("/records/java/regions");
  await expect(page).toHaveURL(/\/records\/java$/);
  await page.goto("/records/java/33");
  const regions = page.getByRole("region", { name: m.recordsAcrossOpenings("en") });
  const opening = m.recordsRegionRanged(
    { opening: "(2n+3) × 4", bounds: m.recordsRegionUnbounded({ variable: "n" }, "en") },
    "en",
  );
  await expect(regions.getByText(opening, { exact: true })).toBeVisible();
  await expect(
    regions.getByRole("link", { name: "Copper Bolt 5×5 · Copper Bolt" }),
  ).toHaveAttribute("href", "/builds/1");
  await expect(page).toPassAxe();
});
