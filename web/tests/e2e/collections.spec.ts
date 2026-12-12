import type { Page } from "@playwright/test";
import * as m from "@/locales/messages.gen";
import { shareSessionWithIslands, signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

/** Create a collection from the collections page; it opens in edit mode. */
async function createCollection(page: Page, title: string, visibility = m.collectionPrivate("en")) {
  await page.goto("/me/collections");
  await page.getByRole("link", { name: m.collectionsNew("en") }).click();
  await page.getByRole("textbox", { name: m.collectionTitle("en") }).fill(title);
  await page.getByRole("radio", { name: new RegExp(`^${visibility}`) }).check();
  await page.getByRole("button", { name: m.collectionsCreate("en") }).click();
  await expect(page).toHaveURL(/\/collections\/[\da-f-]+\?edit=1$/);
}

test.describe("signed in", () => {
  test.beforeEach(async ({ context, page }) => {
    await signInAs(context, "member");
    await shareSessionWithIslands(page, "member");
  });

  test("adds a build from the picker at once, and creates a collection holding it", async ({
    page,
  }) => {
    await createCollection(page, "Compact doors");
    await page.goto("/builds/1");
    await page.getByRole("button", { name: m.buildMore("en") }).click();
    await page.getByRole("link", { name: m.collectionsAddAction("en") }).click();
    const dialog = page.getByRole("dialog", { name: m.collectionsAdd("en") });
    const compact = dialog.getByRole("checkbox", { name: /Compact doors/ });
    await compact.check();
    await dialog.getByRole("textbox", { name: m.collectionsNewOr("en") }).fill("To try");
    await dialog.getByRole("button", { name: m.collectionsCreateShort("en") }).click();
    await expect(dialog.getByRole("checkbox", { name: /To try/ })).toBeChecked();
    await expect(page).toPassAxe();

    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: m.buildMore("en") })).toBeFocused();
    await page.reload();
    await page.getByRole("button", { name: m.buildMore("en") }).click();
    await page.getByRole("link", { name: m.collectionsAddAction("en") }).click();
    await dialog.getByRole("checkbox", { name: /To try/ }).uncheck();
    await expect(dialog.getByRole("checkbox", { name: /To try/ })).not.toBeChecked();
    await expect(dialog.getByRole("checkbox", { name: /Compact doors/ })).toBeChecked();
  });

  test("keeps a private collection from everyone else", async ({ page, browser }) => {
    await createCollection(page, "Secret");
    const address = page.url().replace("?edit=1", "");
    const visitor = await browser.newPage();
    const response = await visitor.goto(address);
    expect(response?.status()).toBe(404);
    await visitor.close();
  });
});
