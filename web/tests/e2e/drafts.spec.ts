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
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Copper Bolt");

  await hydrated(page);
  const views = page.getByRole("group", { name: m.draftView("en") });
  await views.getByText(m.draftViewPreview("en")).click();
  const preview = page.locator('[data-swap="preview"]');
  await expect(preview.getByRole("heading", { level: 1 })).toHaveText("Copper Bolt");
});

test("lists what is missing instead of submitting an unfinished draft", async ({ page }) => {
  await page.goto("/me/builds");
  await page.getByRole("button", { name: "Door", exact: true }).click();
  await hydrated(page);
  await page.getByRole("button", { name: m.draftSubmit("en") }).click();
  const summary = page.getByRole("alert").filter({ hasText: m.draftBlockersTitle("en") });
  const missing = summary.getByRole("link", { name: /Clear opening width/ });
  await expect(missing).toBeVisible();
  await missing.click();
  await expect(page.locator("#field-opening_width")).toBeInViewport();
});
