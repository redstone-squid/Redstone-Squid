import { localizePath } from "@/locales/locale";
import * as m from "@/locales/messages.gen";
import * as workbenchMessages from "@/locales/messages-workbench.gen";
import { test, expect } from "@tests/support/test";
import { captureForReview } from "@tests/support/review-screenshot";

test.use({ video: "on" });

test("switches the draft scenario with a link that keeps the theme", async ({ page }) => {
  await page.goto("/design-system-trial?theme=dark");
  const scenario = page.getByRole("link", { name: m.trialUploadScenario("en") });
  await scenario.click();
  await expect(page).toHaveURL(/\?theme=dark&scenario=upload-retry$/);
  await expect(scenario).toHaveAttribute("aria-current", "true");
  const upload = page.getByLabel(workbenchMessages.trialUpload("en"));
  await expect(page.locator("astro-island[ssr]").filter({ has: upload })).toHaveCount(0);
  await upload.setInputFiles({
    name: "door.schem",
    mimeType: "application/octet-stream",
    buffer: Buffer.from("fixture"),
  });
  await expect(page.getByRole("alert")).toHaveText(workbenchMessages.trialUploadFailure("en"));
});

for (const locale of ["en", "zh-CN"] as const) {
  test(`${locale} / draft workflow`, async ({ page, browserName }, testInfo) => {
    await page.goto(localizePath("/design-system-trial?scenario=retry", locale));
    const title = page.getByRole("textbox", {
      name: workbenchMessages.workbenchBuildTitle(locale),
    });
    const width = page.getByRole("textbox", { name: workbenchMessages.trialWidth(locale) });
    const version = page.getByRole("combobox", {
      name: workbenchMessages.workbenchMinecraftVersion(locale),
    });
    const save = page.getByRole("button", {
      name: workbenchMessages.workbenchSaveDraft(locale),
      exact: true,
    });
    await save.click();
    await expect(title).toHaveAttribute("aria-invalid", "true");
    await expect(title).toHaveAccessibleDescription(workbenchMessages.trialRequired(locale));
    await title.fill("Copper Bolt");
    await width.fill("5");
    await page
      .getByRole("searchbox", { name: workbenchMessages.trialFindVersion(locale) })
      .fill("1.21.4");
    await expect(version.getByRole("option", { name: "Bedrock 1.21.50" })).toHaveCount(0);
    await version.selectOption("Java 1.21.4");
    const filename = "door.schem";
    await page.getByLabel(workbenchMessages.trialUpload(locale)).setInputFiles({
      name: filename,
      mimeType: "application/octet-stream",
      buffer: Buffer.from("fixture"),
    });
    await expect(page.getByRole("progressbar")).toBeVisible();
    await expect(save).toBeDisabled();
    await expect(
      page.getByText(workbenchMessages.trialAttachment({ filename }, locale)),
    ).toBeVisible();
    await save.click();
    await page
      .getByRole("button", { name: workbenchMessages.trialRetry(locale), exact: true })
      .click();
    await expect(page.getByRole("status")).toHaveText(workbenchMessages.trialSaved(locale));
    await expect(title).toHaveValue("Copper Bolt");
    // The review suite runs axe in Chromium; compatibility projects exercise the workflow.
    // Playwright's Firefox 1572 crashes in axe on this form.
    // eslint-disable-next-line playwright/no-conditional-in-test
    if (browserName === "chromium") {
      // eslint-disable-next-line playwright/no-conditional-expect
      await expect(page).toPassAxe();
      await title.focus();
      await captureForReview(page, testInfo, `trial-svelte-${locale}`, "allow");
    }
    await page
      .getByRole("combobox", { name: workbenchMessages.trialCategory(locale) })
      .selectOption("utility");
    await expect(width).toHaveCount(0);
    await title.fill("Reserved");
    await save.click();
    await expect(title).toHaveAccessibleDescription(workbenchMessages.trialReserved(locale));
    await expect(title).toHaveAttribute("aria-invalid", "true");
  });

  test(`${locale} / dialog keyboard behavior`, async ({ page }) => {
    await page.goto(localizePath("/design-system/overlays", locale));
    const trigger = page.getByRole("button", {
      name: workbenchMessages.workbenchNewDraft(locale),
      exact: true,
    });
    await trigger.scrollIntoViewIfNeeded();
    await expect(trigger).toBeEnabled();
    await trigger.focus();
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog");
    const close = dialog.getByRole("button", {
      name: workbenchMessages.workbenchCloseDialog(locale),
    });
    const save = dialog.getByRole("button", { name: workbenchMessages.workbenchSaveDraft(locale) });
    await expect(dialog).toBeVisible();
    await expect(
      dialog.getByRole("textbox", { name: workbenchMessages.workbenchBuildTitle(locale) }),
    ).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(close).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(save).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(close).toBeFocused();
    await expect(page).toPassAxe();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(trigger).toBeFocused();
  });

  test.describe(`${locale} with JavaScript disabled`, () => {
    test.use({ javaScriptEnabled: false });

    test("renders the form on the server", async ({ page }) => {
      await page.goto(localizePath("/design-system-trial", locale));
      await expect(
        page.getByRole("textbox", { name: workbenchMessages.workbenchBuildTitle(locale) }),
      ).toBeVisible();
      await expect(
        page.getByRole("textbox", { name: workbenchMessages.trialWidth(locale) }),
      ).toBeVisible();
      await expect(
        page.getByRole("combobox", { name: workbenchMessages.workbenchMinecraftVersion(locale) }),
      ).toBeVisible();
    });
  });
}
