import { openHeader } from "@tests/support/header";
import { LOCALES } from "@/locales/locale";
import * as m from "@/locales/messages.gen";
import { expect, test } from "@tests/support/test";

test("the language selector preserves a detail URL and its query", async ({ page }) => {
  await page.goto("/restrictions/zero-tick?view=compact");
  await openHeader(page, "en");
  const header = page.getByRole("banner");
  await header
    .getByLabel(`${LOCALES.en.short} · ${LOCALES.en.label} · ${m.navLanguage("en")}`)
    .click();
  await header.getByRole("link", { name: LOCALES["zh-CN"].label }).click();
  await expect(page).toHaveURL("/zh-cn/restrictions/zero-tick?view=compact");
  await expect(page.locator("html")).toHaveAttribute("lang", "zh-CN");
});
