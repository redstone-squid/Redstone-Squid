import { openHeader } from "@tests/support/header";
import { expect, test } from "@tests/support/test";
import * as m from "@/locales/messages.gen";

test.describe("native header search", () => {
  test.use({ javaScriptEnabled: false });

  test("narrow header menu holds the build search field", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await page.goto("/about");
    await openHeader(page, "en");
    const query = page
      .getByRole("banner")
      .getByRole("searchbox", { name: m.navSearchBuilds("en") });
    await query.fill("door");
    await query.press("Enter");
    await expect(page).toHaveURL("/search?scope=builds&q=door");
  });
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
  const title = "Thunderbolt Copper Bolt 5×5";
  const build = hits.getByRole("link", { name: title, exact: true });
  await expect(build).toBeVisible();
  await expect(
    hits.getByRole("link", {
      name: "Fastest Smallest Observerless 5×5 seamless door (Directional)",
    }),
  ).toBeVisible();
  await expect(hits.getByRole("link", { name: "Seamless", exact: true })).toHaveAttribute(
    "href",
    "/tags/seamless",
  );

  await filter.press("ArrowDown");
  await expect(
    hits.getByRole("link", { name: m.buildPreviewAlt({ title: "Thunderbolt" }, "en") }),
  ).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(build).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("ArrowUp");
  await expect(filter).toBeFocused();
  // No page is called "door", so Enter opens the full results.
  await filter.press("Enter");
  await expect(page).toHaveURL("/search?q=door");
});
