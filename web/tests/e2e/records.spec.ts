import type { RecordCategoryChoices } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { buildKindLabel, recordCriterionLabel, versionScopeLabel } from "@/locales/vocabulary.gen";
import { expect, openNavigation, test } from "@tests/support/test";
import { signInAs } from "@tests/support/session";

// Fixture records from tests/fixtures/api.ts.
const fastestDoor = "Fastest Smallest 5×5 seamless door";

/** The edition and version picker's button. */
const scope = (locale: "en" | "zh-CN", edition: "Java" | "Bedrock", version?: string) =>
  m.recordsScopeCurrent(
    {
      edition: edition === "Java" ? m.recordsEditionJava(locale) : m.recordsEditionBedrock(locale),
      version: version ?? versionScopeLabel("all_time", locale),
    },
    locale,
  );

test("shows a record's classification and holders", async ({ page }) => {
  await page.goto("/records/java/11-fastest-smallest-observerless-5-5-seamless-door-directional");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(fastestDoor);
  await expect(page.getByText(versionScopeLabel("all_time", "en"))).toBeVisible();
  await expect(page.getByText("Observerless Directional", { exact: true })).toBeVisible();
  await expect(
    page
      .getByRole("heading", { level: 2, name: "Thunderbolt Copper Bolt 5×5", exact: true })
      .getByRole("link"),
  ).toHaveAttribute("href", "/builds/1");
  // The holder's gallery opens a lightbox, so a button leads to the build.
  await page.getByRole("link", { name: m.buildView("en") }).click();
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
    page.getByRole("link", { name: "Thunderbolt Copper Bolt 5×5", exact: true }),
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

test("opens the records section on Java and switches to Bedrock with the filters kept", async ({
  page,
}) => {
  await page.goto("/zh-cn/records");
  await expect(page).toHaveURL("/zh-cn/records/java");
  await page.getByRole("link", { name: new RegExp(buildKindLabel("extender", "zh-CN")) }).click();
  const picker = page.getByRole("button", { name: scope("zh-CN", "Java") });
  await expect(page.locator("astro-island[ssr]").filter({ has: picker })).toHaveCount(0);
  await picker.click();
  // Hydrated, the edition switches the list in place, so another edition is one load away.
  const panel = page.getByRole("dialog", { name: m.recordsScope("zh-CN") });
  await panel.getByText(m.recordsEditionBedrock("zh-CN"), { exact: true }).click();
  await expect(panel.getByRole("radio", { name: m.recordsEditionBedrock("zh-CN") })).toBeChecked();
  await panel.getByRole("link", { name: versionScopeLabel("all_time", "zh-CN") }).click();
  await expect(page).toHaveURL("/zh-cn/records/bedrock?kind=extender");
  await expect(page.getByText(m.recordsNoMatch("zh-CN"))).toBeVisible();
  await page.goto("/zh-cn/about");
  const navigation = await openNavigation(page, "zh-CN");
  await navigation.getByRole("link", { name: m.navRecords("zh-CN") }).click();
  await expect(page).toHaveURL("/zh-cn/records/bedrock");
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
  const series = page.getByRole("region", { name: "Fastest · Seamless door" });
  // Series cards, previews included, lead to their records.
  await expect(series.locator('a[href^="/builds/"]')).toHaveCount(0);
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

test("lists every kind together on the All tab, without door filters or series", async ({
  page,
}) => {
  await page.goto("/records/java");
  await page.getByRole("link", { name: m.recordsKindAll("en"), exact: true }).click();
  await expect(page).toHaveURL("/records/java?kind=all");
  const table = page.getByRole("table");
  await expect(table.getByRole("row", { name: /5×5 seamless door/ })).toBeVisible();
  await expect(table.getByRole("row", { name: /Piston extender/ })).toBeVisible();
  await expect(page.getByRole("navigation", { name: m.recordsView("en") })).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: m.doorOpeningLabel("en") })).toHaveCount(0);
  await expect(page.getByText(m.recordsFilterMore("en"), { exact: true })).toBeVisible();
});

test("keeps the header menu reachable above More filters", async ({ page }) => {
  await page.goto("/records/java");
  const navigation = await openNavigation(page, "en");
  await expect(navigation.getByRole("link", { name: m.navBuilds("en") })).toBeVisible();
});

test("folds the secondary filters away, keeping those in use and remembering the choice", async ({
  page,
}) => {
  await page.goto("/records/java");
  const creator = page.getByRole("button", {
    name: new RegExp(`^${m.recordsFilterCreator("en")}`),
  });
  await expect(page.getByRole("button", { name: /^Pattern/ })).toBeVisible();
  await expect(creator).toBeHidden();
  await page.locator("summary", { hasText: m.recordsFilterMore("en") }).click();
  await expect(creator).toBeVisible();
  // The page reads the choice back, so the next listing starts unfolded.
  await page.reload();
  await expect(creator).toBeVisible();
  await page.locator("summary", { hasText: m.recordsFilterFewer("en") }).click();
  await expect(creator).toBeHidden();
  await page.goto("/records/java?width_min=3");
  await expect(
    page.getByRole("button", { name: new RegExp(`^${m.recordsFilterSize("en")}`) }),
  ).toBeVisible();
  await expect(creator).toBeHidden();
  await expect(page).toPassAxe();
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

test("narrows records by kind, door size and version scope through links", async ({ page }) => {
  await page.goto("/zh-cn/records/java");
  const nineByNine = "9×9";
  await page.getByRole("link", { name: nineByNine, exact: true }).click();
  await expect(page).toHaveURL("/zh-cn/records/java?opening=9x9");
  await expect(page.getByText(m.recordsNoMatch("zh-CN"))).toBeVisible();
  // The filter row and the empty state both offer it.
  await page
    .getByRole("link", { name: m.recordsClearFilters("zh-CN") })
    .first()
    .click();
  await expect(page).toHaveURL("/zh-cn/records/java");

  await page.getByRole("link", { name: new RegExp(buildKindLabel("extender", "zh-CN")) }).click();
  await expect(page).toHaveURL("/zh-cn/records/java?kind=extender");
  await expect(page.getByRole("link", { name: nineByNine, exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: scope("zh-CN", "Java") }).click();
  await page.getByRole("link", { name: versionScopeLabel("up_to_date", "zh-CN") }).click();
  await expect(page).toHaveURL("/zh-cn/records/java?kind=extender&scope=up_to_date");
  await expect(page).toPassAxe();
});

test("opens a server alias or, once hydrated, a fixed release from the picker", async ({
  page,
}) => {
  await page.goto("/records/java");
  await page.getByRole("button", { name: scope("en", "Java") }).click();
  await page.getByRole("link", { name: /example-server/ }).click();
  await expect(page).toHaveURL("/records/java?scope=example-server");
  const picker = page.getByRole("button", { name: scope("en", "Java", "example-server") });
  await expect(page.locator("astro-island[ssr]").filter({ has: picker })).toHaveCount(0);
  await picker.click();
  await page.getByRole("link", { name: "1.21.6", exact: true }).click();
  await expect(page).toHaveURL("/records/java?scope=6");
  await expect(page.getByRole("button", { name: scope("en", "Java", "1.21.6") })).toBeVisible();
});

test.describe("without JavaScript", () => {
  test.use({ javaScriptEnabled: false });

  test("retains a release through record detail and returns with the browser's own URL", async ({
    page,
  }) => {
    await page.goto("/records/java?view=grid&criterion=fastest_smallest&scope=6");
    await page.getByRole("link", { name: "12 gt", exact: true }).click();
    await expect(page).toHaveURL(/\/records\/java\/11-[^?]+\?version=6$/);

    const navigation = await openNavigation(page, "en");
    await navigation.getByRole("link", { name: m.navRecords("en") }).click();
    await expect(page).toHaveURL("/records/java?scope=6");
    await page.goBack();
    await expect(page).toHaveURL(/\/records\/java\/11-[^?]+\?version=6$/);
    await page.goBack();
    await expect(page).toHaveURL("/records/java?view=grid&criterion=fastest_smallest&scope=6");

    await page.goto("/records/java");
    await expect(page.getByRole("button", { name: scope("en", "Java") })).toBeVisible();
  });

  test("the picker leads to every release, keeping the filters", async ({ page }) => {
    await page.goto("/records/java?kind=extender");
    await page.getByRole("button", { name: scope("en", "Java") }).click();
    await page.getByRole("link", { name: m.recordsScopeMore("en") }).click();
    await expect(page).toHaveURL("/records/java/releases?kind=extender");
    await expect(page.getByRole("region", { name: "1.21" })).toBeVisible();
    await page.getByRole("link", { name: "1.21.6", exact: true }).click();
    await expect(page).toHaveURL("/records/java?kind=extender&scope=6");
  });
});

test("old release pages lead to the list and the record at that release", async ({ page }) => {
  await page.goto("/records/java/releases/5?kind=door&cursor=x");
  await expect(page).toHaveURL("/records/java?kind=door&scope=5");
  await page.goto("/records/java/releases/5?title=11");
  await expect(page).toHaveURL(/^[^?]*\/records\/java\/11-[^?]*\?version=5$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(fastestDoor);
});

test("applies a typed opening on Enter and shows why the API rejects one", async ({ page }) => {
  await page.goto("/records/java?tag=flush");
  const field = page.getByRole("textbox", { name: m.doorOpeningLabel("en") });
  // Before the filters hydrate, Enter would load the page instead of swapping the results.
  await expect(page.locator("astro-island[ssr]").filter({ has: field })).toHaveCount(0);
  await field.fill("nxn");
  await field.press("Enter");
  await expect(page).toHaveURL("/records/java?tag=flush&opening=nxn");
  await expect(page.getByText(m.recordsNoMatch("en"))).toBeHidden();

  // The fixture API rejects this one; the field keeps it and says why.
  await field.fill("3x3x3x3");
  await field.press("Enter");
  await expect(page).toHaveURL("/records/java?tag=flush&opening=3x3x3x3");
  await expect(page.getByText("Check the search syntax and try again.")).toBeVisible();
  await expect(field).toHaveValue("3x3x3x3");
  await expect(page).toPassAxe();
});

test("focuses the option search when a searchable filter pill opens", async ({ page }) => {
  await page.route("**/v1/records/choices?*", async (route) => {
    const response = await route.fetch();
    const choices = (await response.json()) as RecordCategoryChoices;
    const patterns = Array.from({ length: 9 }, (_, index) => ({
      value: `pattern-${index}`,
      name: `Pattern ${index}`,
    }));
    await route.fulfill({ response, json: { ...choices, patterns } });
  });
  await page.goto("/records/java");
  const pill = page.getByRole("button", { name: new RegExp(`^${m.recordsFilterPattern("en")}`) });
  const search = page.getByPlaceholder(m.recordsFilterSearch("en"), { exact: true });
  await expect(search).toHaveCount(1);

  await pill.click();
  await expect(search).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(pill).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(search).toBeFocused();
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
  // The swap replaces the header, whose picker hydrates again with links that keep the pattern.
  const picker = page.getByRole("button", { name: scope("en", "Java") });
  await expect(page.locator("astro-island[ssr]").filter({ has: picker })).toHaveCount(0);
  await picker.click();
  await expect(page.getByRole("link", { name: "1.21.6", exact: true })).toHaveAttribute(
    "href",
    "/records/java?pattern=funnel&scope=6",
  );
  await page.keyboard.press("Escape");
  // The pill names the pattern, and its clear link lists every category again.
  await expect(
    page.getByRole("button", { name: `${m.recordsFilterPattern("en")} Funnel` }),
  ).toBeVisible();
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
  await expect(regions.getByRole("link", { name: "Thunderbolt" })).toHaveAttribute(
    "href",
    "/builds/1",
  );
  await expect(page).toPassAxe();
});

test("reports that a build nobody has submitted should hold a record", async ({
  context,
  page,
}) => {
  await signInAs(context, "member");
  await page.goto("/records/java/11-fastest-smallest-observerless-5-5-seamless-door-directional");
  await page.getByRole("link", { name: m.recordReport("en") }).click();
  // A problem with the holder itself goes to the holder's own form.
  await expect(
    page.getByRole("link", {
      name: m.recordReportHolder({ build: "Thunderbolt" }, "en"),
    }),
  ).toHaveAttribute("href", "/builds/1/report");
  await page
    .getByRole("textbox", { name: m.recordReportNote("en") })
    .fill("A 4-tick version on my server, not submitted yet");
  await expect(page).toPassAxe();
  await page.getByRole("button", { name: m.buildReportSend("en") }).click();
  await expect(page.getByRole("status").filter({ hasText: m.buildReportSent("en") })).toBeVisible();
});
