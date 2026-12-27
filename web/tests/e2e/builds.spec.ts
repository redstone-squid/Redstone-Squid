import * as m from "@/locales/messages.gen";
import { expect, test } from "@tests/support/test";

// Build 1 in tests/fixtures/api.ts has two displayable images.
test("pages through a build's images in the lightbox instead of leaving for the file", async ({
  page,
}) => {
  await page.goto("/builds/1");
  // Scrolling to the gallery starts hydration. Until then its link opens the image file.
  const open = page.getByRole("link", { name: m.catalogueGalleryOpen("en") });
  await open.scrollIntoViewIfNeeded();
  await expect(page.locator("astro-island[ssr]")).toHaveCount(0);
  await open.click();

  const dialog = page.getByRole("dialog", {
    name: m.catalogueGalleryPosition({ current: 1, total: 2 }, "en"),
  });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: m.commonNext("en") }).click();
  await expect(
    page.getByRole("dialog", { name: m.catalogueGalleryPosition({ current: 2, total: 2 }, "en") }),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/builds\/1$/);
});

test("keeps a door search and its filters together when selecting a release", async ({ page }) => {
  await page.goto("/builds?kind=door&opening=nxn&creator=1&creator_match=exact");
  const search = page.getByRole("main").getByRole("searchbox", { name: m.navSearchBuilds("en") });
  await expect(page.locator("astro-island[ssr]").filter({ has: search })).toHaveCount(0);
  await search.fill("piston");
  await search.blur();
  await expect(page).toHaveURL(/q=piston/);
  // The search swaps the header too, so the picker's links carry the new address.
  const picker = page.getByRole("button", { name: m.buildsScopeAny("en") });
  await expect(page.locator("astro-island[ssr]").filter({ has: picker })).toHaveCount(0);
  await picker.click();
  const panel = page.getByRole("dialog", { name: m.recordsScope("en") });
  await panel.locator("label", { hasText: m.recordsEditionJava("en") }).click();
  await panel.getByRole("link", { name: "Java 1.21", exact: true }).click();
  await expect(page).toHaveURL(/version=1\.21/);
  const params = new URL(page.url()).searchParams;
  expect(Object.fromEntries(params)).toMatchObject({
    kind: "door",
    opening: "nxn",
    q: "piston",
    creator: "1",
    creator_match: "exact",
    edition: "java",
  });
});
