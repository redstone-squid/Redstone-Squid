import type { Page } from "@playwright/test";
import * as m from "@/locales/messages.gen";
import { THEME_COLORS } from "@/ui/themes";
import { expect, test } from "@tests/support/test";

const html = (page: Page) => page.locator("html");
const themeColor = (page: Page) => page.locator('meta[name="theme-color"]');
const option = (page: Page, group: string, name: string) =>
  page.getByRole("group", { name: group }).getByRole("button", { name });
const themeButton = (page: Page, name: string) => option(page, m.footerTheme("zh-CN"), name);

test("switches in place and keeps the theme on the next page", async ({ page, context }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/zh-cn/builds");
  await expect(themeColor(page)).toHaveAttribute("content", THEME_COLORS.light);
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(themeColor(page)).toHaveAttribute("content", THEME_COLORS.dark);
  await page.getByRole("button", { name: m.footerAppearance("zh-CN") }).click();
  await themeButton(page, m.footerThemeLight("zh-CN")).click();
  await expect(html(page)).toHaveAttribute("data-theme", "light");
  const saved = async () => (await context.cookies()).find(({ name }) => name === "theme")?.value;
  await expect.poll(saved).toBe("light");
  await page.goto("/zh-cn/records/java");
  await expect(html(page)).toHaveAttribute("data-theme", "light");
});
