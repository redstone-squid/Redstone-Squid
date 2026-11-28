import { expect, test } from "@tests/support/test";
import * as m from "@/locales/messages.gen";

for (const [prefix, locale] of [
  ["", "en"],
  ["/zh-cn", "zh-CN"],
] as const) {
  test(`header search dialog opens catalogue results at ${prefix}/search`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await page.goto(`${prefix}/about`);
    await page
      .getByRole("banner")
      .getByRole("link", { name: m.navSearch(locale) })
      .click();
    const query = page.getByRole("dialog").getByRole("searchbox");
    await expect(query).toBeFocused();
    await query.fill("door");
    await query.press("Enter");
    await expect(page).toHaveURL(new RegExp(`${prefix}/search\\?q=door$`));
    const main = page.getByRole("main");
    await expect(main.getByRole("searchbox")).toHaveValue("door");
    await expect(main.locator(`a[href^="${prefix}/builds/"]`).first()).toBeVisible();
  });
}

// Ctrl+K is not a typing key, so it should open search even from another field.
test("keyboard shortcut opens search from a focused field", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/search?q=door");
  const modifier = await page.evaluate(() =>
    /Mac|iPhone|iPad/.test(navigator.platform) ? "Meta" : "Control",
  );
  await page.getByRole("main").getByRole("searchbox").focus();
  await page.keyboard.press(`${modifier}+k`);
  const input = page.getByRole("dialog").getByRole("searchbox");
  await expect(input).toBeFocused();
  await expect(input).toHaveValue("");
});
