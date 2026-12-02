import { openHeader } from "@tests/support/header";
import { expect, test } from "@tests/support/test";
import * as m from "@/locales/messages.gen";

test.describe("native header search", () => {
  test.use({ javaScriptEnabled: false });

  for (const [prefix, locale] of [
    ["", "en"],
    ["/zh-cn", "zh-CN"],
  ] as const) {
    test(`header field submits build search at ${prefix}/search`, async ({ page }) => {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.goto(`${prefix}/about`);
      const header = page.getByRole("banner");
      const query = header.getByRole("searchbox", { name: m.navSearchBuilds(locale) });
      await query.fill("door");
      await query.press("Enter");
      await expect(page).toHaveURL(`${prefix}/search?scope=builds&q=door`);
      const main = page.getByRole("main");
      await expect(main.getByRole("searchbox")).toHaveValue("door");
      await expect(main.locator(`a[href^="${prefix}/builds/"]`).first()).toBeVisible();
      await expect(main.locator(`a[href^="${prefix}/records/"]`)).toHaveCount(0);
      await main.getByRole("searchbox").fill("piston");
      await main.getByRole("button", { name: m.navSearch(locale) }).click();
      await expect(page).toHaveURL(`${prefix}/search?scope=builds&q=piston`);
    });
  }

  test("the header search icon submits the query", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/about");
    const header = page.getByRole("banner");
    await header.getByRole("searchbox", { name: m.navSearchBuilds("en") }).fill("door");
    await header.getByRole("button", { name: m.navSearchBuilds("en") }).click();
    await expect(page).toHaveURL("/search?scope=builds&q=door");
  });

  test("narrow header links directly to the build search page", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await page.goto("/about");
    await openHeader(page, "en");
    await page
      .getByRole("banner")
      .getByRole("link", { name: m.navSearchBuilds("en") })
      .click();
    await expect(page).toHaveURL("/search?scope=builds");
    await expect(page.getByRole("main").getByRole("searchbox")).toBeVisible();
  });
});

test("shortcut opens a separate palette and returns focus to the header field", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/zh-cn/about");
  const modifier = await page.evaluate(() =>
    /Mac|iPhone|iPad/.test(navigator.platform) ? "Meta" : "Control",
  );
  const query = page.getByRole("banner").getByRole("searchbox");
  await query.fill("door");
  await page.keyboard.press(`${modifier}+k`);

  const palette = page.getByRole("dialog", { name: m.commandPaletteTitle("zh-CN") });
  const filter = palette.getByRole("searchbox");
  await expect(filter).toBeFocused();
  await expect(filter).toHaveValue("");
  await page.keyboard.press("Escape");
  await expect(query).toBeFocused();
  await expect(query).toHaveValue("door");

  await page.keyboard.press(`${modifier}+k`);
  // Reopening clears the field, so type only once the palette has focus again.
  await expect(filter).toBeFocused();
  await filter.fill(m.navRecords("zh-CN"));
  await expect(palette.getByRole("link", { name: m.navBuilds("zh-CN"), exact: true })).toHaveCount(
    0,
  );
  // Let the live hits land first: WebKit logs a cross-origin request that navigation aborts
  // as an access control failure, and the test API is on another origin.
  await expect(palette.getByRole("list", { name: m.searchTitle("zh-CN") })).toBeVisible();
  await filter.press("Enter");
  await expect(page).toHaveURL("/zh-cn/records/java");
});

test("palette lists matching builds and records as the visitor types", async ({ page }) => {
  await page.goto("/about");
  const modifier = await page.evaluate(() =>
    /Mac|iPhone|iPad/.test(navigator.platform) ? "Meta" : "Control",
  );
  await page.keyboard.press(`${modifier}+k`);
  const palette = page.getByRole("dialog", { name: m.commandPaletteTitle("en") });
  const filter = palette.getByRole("searchbox");
  await filter.fill("door");
  const hits = palette.getByRole("list", { name: m.searchTitle("en") });
  const title = "Copper Bolt 5×5 · Copper Bolt";
  const build = hits.getByRole("link", { name: title, exact: true });
  await expect(build).toBeVisible();
  await expect(
    hits.getByRole("link", {
      name: "Fastest Smallest Observerless 5×5 seamless door (Directional)",
    }),
  ).toBeVisible();
  // The tag hit has no page to link to yet.
  await expect(palette.getByText("Seamless", { exact: true })).toHaveCount(0);

  await filter.press("ArrowDown");
  await expect(hits.getByRole("link", { name: m.buildPreviewAlt({ title }, "en") })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(build).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("ArrowUp");
  await expect(filter).toBeFocused();
  // No page is called "door", so Enter opens the full results.
  await filter.press("Enter");
  await expect(page).toHaveURL("/search?q=door");
});

test.describe("search results", () => {
  test("scope tabs narrow the results and keep the query", async ({ page }) => {
    await page.goto("/search?q=door");
    const results = page.getByRole("list", { name: m.searchResults("en") });
    const record = results.getByRole("link", {
      name: "Fastest Smallest Observerless 5×5 seamless door (Directional)",
    });
    await expect(record).toBeVisible();
    await page
      .getByRole("navigation", { name: m.searchScopes("en") })
      .getByRole("link", { name: new RegExp(`^${m.navBuilds("en")}`) })
      .click();
    await expect(page).toHaveURL("/search?q=door&scope=builds");
    await expect(
      results.getByRole("link", { name: "Copper Bolt 5×5 · Copper Bolt", exact: true }),
    ).toBeVisible();
    await expect(record).toHaveCount(0);
    await expect(page.getByRole("main").getByRole("searchbox")).toHaveValue("door");
    await expect(page).toPassAxe();
  });

  // The field's description is covered in the SearchBox unit test; a page visit would log the
  // 400 as a console error.
  test("a query the API rejects answers 400 with the reason", async ({ request }) => {
    const response = await request.get("/search?q=syntax:error");
    expect(response.status()).toBe(400);
    expect(await response.text()).toContain("Check the search syntax and try again.");
  });

  test("an empty scoped search offers to search everything", async ({ page }) => {
    await page.goto("/search?q=no+such+door&scope=builds");
    await expect(page.getByText(m.searchNoResults({ query: "no such door" }, "en"))).toBeVisible();
    await page.getByRole("link", { name: m.searchEverything("en") }).click();
    await expect(page).toHaveURL("/search?q=no+such+door");
  });
});
