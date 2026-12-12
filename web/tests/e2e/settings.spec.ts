import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";
import type { Page } from "@playwright/test";

/** The page's announcement with this text; a settings page has several status regions. */
const announced = (page: Page, text: string) => page.getByRole("status").filter({ hasText: text });

// Saving moves between pages; without reduced motion a quick click aborts the cross-fade.
test.use({ reducedMotion: "reduce" });

test.beforeEach(async ({ context }) => {
  await signInAs(context, "member");
});

test("a switch saves in place and the page reloads with it", async ({ page }) => {
  await page.goto("/settings/notifications");
  const dm = page.getByRole("switch", { name: m.settingsChannelDiscord("en") });
  await dm.check();
  await expect(announced(page, m.settingsSaved("en"))).toHaveCount(1);
  await expect(page).toHaveURL("/settings/notifications");
  await page.reload();
  await expect(dm).toBeChecked();
});

test("revoking a device asks first, then marks it revoked", async ({ page }) => {
  await page.goto("/settings/apps");
  await page
    .getByRole("button", { name: m.settingsRevokeNamed({ name: "Workshop laptop" }, "en") })
    .click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: m.settingsRevoke("en") }).click();
  await expect(announced(page, m.settingsRevokedNotice("en"))).toHaveCount(1);
  await expect(page.getByText(m.settingsRevoked("en"), { exact: true })).toBeVisible();
});

test("a new server's key appears once and never in the address", async ({ page }) => {
  await page.goto("/settings/servers");
  await page.getByRole("textbox", { name: m.settingsServerLabel("en") }).fill("Survival");
  await page.getByRole("button", { name: m.settingsServerAddButton("en") }).click();
  await expect(page.getByText("sq_paper_fixture_secret_0123456789")).toBeAttached();
  expect(page.url()).not.toContain("sq_paper");
  await page.goto("/settings/servers");
  await expect(page.getByText("sq_paper_fixture_secret_0123456789")).toHaveCount(0);
});
