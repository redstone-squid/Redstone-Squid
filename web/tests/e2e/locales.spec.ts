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

test("the language menu closes on Escape and on a click outside it", async ({ page }) => {
  await page.goto("/restrictions/zero-tick");
  await openHeader(page, "en");
  const trigger = page.getByRole("banner").getByRole("button", {
    name: `${LOCALES.en.short} · ${LOCALES.en.label} · ${m.navLanguage("en")}`,
  });
  const menu = page.getByRole("list", { name: m.navLanguage("en") });

  await trigger.click();
  await expect(menu).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(menu).toBeHidden();
  await expect(trigger).toBeFocused();

  await trigger.click();
  await expect(menu).toBeVisible();
  await page.getByRole("main").click({ position: { x: 5, y: 5 } });
  await expect(menu).toBeHidden();
});

test("the pseudo-locale formats interface text and stays out of search and menus", async ({
  page,
}) => {
  await page.goto("/en-xa/restrictions/zero-tick");
  await expect(page.locator("html")).toHaveAttribute("lang", "en-XA");
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", "noindex,follow");
  await expect(page.locator('link[hreflang="en-XA"]')).toHaveCount(0);
  await openHeader(page, "en-XA");
  await page.getByLabel(/^\[.*\] · \[.*\]$/).click();
  // Each link also names the language in the page's locale, after its own name.
  const links = page.getByRole("list", { name: /^\[.*\]$/ }).getByRole("link");
  await expect(links).toHaveCount(2);
  await expect(links).toContainText(["English", "简体中文"]);
});

// Error pages are rewrites, so Astro.url there is /404 rather than the requested address.
test("an error page links other languages to the requested address", async ({ request }) => {
  const response = await request.get("/zh-cn/records/unknown?ref=x");
  expect(response.status()).toBe(404);
  expect(await response.text()).toMatch(/href="\/records\/unknown\?ref=x"[^>]*hreflang="en"/);
});
