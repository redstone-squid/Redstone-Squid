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

test("a saved profile keeps its values and confirms the save", async ({ page }) => {
  await page.goto("/settings/profile");
  await page.getByRole("textbox", { name: m.settingsProfileDisplayName("en") }).fill("Piston Pal");
  await page.getByRole("button", { name: m.settingsProfileSave("en") }).click();
  await expect(announced(page, m.settingsProfileSaved("en"))).toHaveCount(1);
  await expect(page.getByRole("textbox", { name: m.settingsProfileDisplayName("en") })).toHaveValue(
    "Piston Pal",
  );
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

for (const name of ["Copper Fan", "width>=5"]) {
  test(`unfollowing ${name} can be undone without leaving the page`, async ({ page }) => {
    await page.goto("/settings/notifications");
    const remove = page.getByRole("button", { name: m.settingsFollowRemoveNamed({ name }, "en") });
    await remove.click();
    await page.getByRole("button", { name: m.settingsFollowUndo("en") }).click();
    await expect(remove).toBeEnabled();
    await page.reload();
    await expect(remove).toBeVisible();
  });
}

test("a new server's key appears once and never in the address", async ({ page }) => {
  await page.goto("/settings/servers");
  await page.getByRole("textbox", { name: m.settingsServerLabel("en") }).fill("Survival");
  await page.getByRole("button", { name: m.settingsServerAddButton("en") }).click();
  await expect(page.getByText("sq_paper_fixture_secret_0123456789")).toBeAttached();
  expect(page.url()).not.toContain("sq_paper");
  await page.goto("/settings/servers");
  await expect(page.getByText("sq_paper_fixture_secret_0123456789")).toHaveCount(0);
});

test.describe("answered with validation errors", () => {
  test.use({ expectedStatuses: [422] });

  test("linking a Java player needs a valid code and consent", async ({ page }) => {
    await page.goto("/settings/connections");
    const code = page.getByRole("textbox", { name: m.settingsLinkJavaCode("en") });
    await code.fill("WRONG");
    await page.getByRole("button", { name: m.settingsContinue("en") }).click();
    await expect(code).toHaveAttribute("aria-invalid", "true");
    await code.fill("LINK1234");
    await page.getByRole("button", { name: m.settingsContinue("en") }).click();
    await page.getByRole("checkbox", { name: m.settingsLinkJavaConsent("en") }).check();
    await page
      .getByRole("button", { name: m.settingsLinkJavaConfirm({ name: "PistonPal" }, "en") })
      .click();
    await expect(announced(page, m.settingsJavaLinked("en"))).toHaveCount(1);
    await expect(page.getByRole("listitem").filter({ hasText: "PistonPal" })).toBeVisible();
  });

  test("deleting the account refuses a mistyped confirmation", async ({ page }) => {
    await page.goto("/settings/account");
    const confirm = page.getByRole("textbox", {
      name: m.settingsTypeToConfirm({ word: m.settingsDeleteWord("en") }, "en"),
    });
    await confirm.fill("delet");
    await page.getByRole("button", { name: m.settingsDeleteConfirm("en") }).click();
    await expect(confirm).toHaveAccessibleDescription(
      new RegExp(m.settingsTypeMismatch({ word: m.settingsDeleteWord("en") }, "en")),
    );
  });
});

test.describe("with JavaScript disabled", () => {
  test.use({ javaScriptEnabled: false });

  test("revoking asks on the page itself", async ({ page }) => {
    await page.goto("/settings/apps");
    await page
      .getByRole("link", { name: m.settingsRevokeNamed({ name: "Workshop laptop" }, "en") })
      .click();
    await expect(page).toHaveURL(/confirm=device/);
    await page
      .getByRole("alert")
      .getByRole("button", { name: m.settingsRevoke("en") })
      .click();
    await expect(page.getByText(m.settingsRevokedNotice("en"))).toBeVisible();
  });
});

for (const section of ["profile", "connections", "servers", "account"]) {
  test(`${section} settings pass axe`, async ({ page }) => {
    await page.goto(`/settings/${section}`);
    await expect(page).toPassAxe();
  });
}
