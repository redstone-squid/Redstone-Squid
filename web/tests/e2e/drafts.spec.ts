import * as m from "@/locales/messages.gen";
import { shareSessionWithIslands, signInAs } from "@tests/support/session";
import type { Page } from "@playwright/test";
import { expect, test } from "@tests/support/test";

/** Wait until the editor's island hydrates; its buttons do nothing before then. */
async function hydrated(page: Page) {
  const editor = page
    .locator("astro-island")
    .filter({ has: page.getByRole("button", { name: m.draftSubmit("en") }) });
  await expect(editor).toHaveCount(1);
  await expect(editor).not.toHaveAttribute("ssr");
}

test.beforeEach(async ({ context, page }) => {
  await signInAs(context, "member");
  await shareSessionWithIslands(page, "member");
});

test("starts a door draft and saves answers as they are typed", async ({ page }) => {
  await page.goto("/me/builds");
  await page.getByRole("button", { name: "Door", exact: true }).click();
  await hydrated(page);
  const saved = page.waitForResponse((response) => response.url().endsWith("/changes"));
  await page.getByRole("textbox", { name: /Build name/ }).fill("Copper Bolt");
  await page.getByRole("textbox", { name: /Build name/ }).blur();
  expect((await saved).ok()).toBe(true);

  await page.reload();
  // The preview has a header of its own.
  const title = page
    .locator('header:not([data-part="preview"] *)')
    .getByRole("heading", { level: 1 });
  await expect(title).toHaveText("Copper Bolt");

  await hydrated(page);
  // Wide enough, the build page sits beside the form.
  await page.setViewportSize({ width: 1440, height: 900 });
  const preview = page.locator('[data-part="preview"]');
  await expect(preview.getByRole("heading", { level: 1 })).toHaveText("Copper Bolt");
});

test("lists what is missing instead of submitting an unfinished draft", async ({ page }) => {
  await page.goto("/me/builds");
  await page.getByRole("button", { name: "Door", exact: true }).click();
  await hydrated(page);
  await page.getByRole("button", { name: m.draftSubmit("en") }).click();
  const summary = page.getByRole("alert").filter({ hasText: m.draftBlockersTitle("en") });
  const missing = summary.getByRole("link", { name: /Door width/ });
  await expect(missing).toBeVisible();
  await missing.click();
  await expect(page.locator("#field-opening_width")).toBeInViewport();
});

test("changes the build kind, naming the answers it deletes", async ({ page }) => {
  await page.goto("/me/builds");
  await page.getByRole("button", { name: "Door", exact: true }).click();
  await hydrated(page);
  await page.getByRole("textbox", { name: /Build name/ }).fill("Copper Bolt");
  await page.getByRole("textbox", { name: /Door width/i }).fill("3");
  const kind = page.getByRole("combobox", { name: m.draftCategory("en") });
  await kind.selectOption("other");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("listitem")).toHaveText([/Door width/i]);
  await dialog.getByRole("button", { name: m.draftCategoryKeep("en") }).click();
  await expect(kind).toHaveValue("door");

  await kind.selectOption("other");
  await dialog.getByRole("button", { name: m.draftCategoryConfirm("en") }).click();
  await expect(page.getByRole("textbox", { name: /Door width/i })).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: /Build name/ })).toHaveValue("Copper Bolt");
  await expect(kind).toHaveValue("other");
});
