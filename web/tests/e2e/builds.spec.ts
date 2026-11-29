import * as m from "@/locales/messages.gen";
import { expect, test } from "@tests/support/test";

// Build 1 in tests/fixtures/api.ts has two displayable images.
test("pages through a build's images in the lightbox instead of leaving for the file", async ({
  page,
}) => {
  await page.goto("/builds/1");
  // Before hydration the open button is a link to the image file.
  await expect(page.locator("astro-island[ssr]")).toHaveCount(0);
  await page.getByRole("button", { name: m.catalogueGalleryOpen("en") }).click();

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
