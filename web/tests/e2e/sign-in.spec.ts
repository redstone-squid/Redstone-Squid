import { openHeader } from "@tests/support/header";
import type { BrowserContext } from "@playwright/test";
import * as m from "@/locales/messages.gen";
import { API_PORT } from "@tests/support/servers";
import { expect, test } from "@tests/support/test";

// These flows navigate several times in a row. Without reduced motion the pages cross-fade,
// so axe can sample half-faded text and a quick click aborts the transition with a console error.
test.use({ reducedMotion: "reduce" });

/** Sign the browser in as one of the fixture API's named sessions. */
async function signInAs(context: BrowserContext, session: "member" | "pending" | "stale") {
  // Playwright's Linux WebKit never sends Secure cookies over HTTP, even to 127.0.0.1, so the
  // session can't reach the test servers. Production is HTTPS.
  test.skip(
    context.browser()?.browserType().name() === "webkit",
    "WebKit drops Secure cookies over HTTP",
  );
  await context.addCookies([
    {
      name: "__Host-squid_session",
      value: `${session}:${test.info().testId}`,
      domain: "127.0.0.1",
      path: "/",
      secure: true,
      httpOnly: true,
    },
    { name: "squid_csrf", value: "fixture-csrf", domain: "127.0.0.1", path: "/", secure: true },
  ]);
}

test.describe("with JavaScript disabled", () => {
  test.use({ javaScriptEnabled: false });

  test("starts sign-in from the header and keeps the localized destination", async ({ page }) => {
    await page.goto("/zh-cn/records?page_size=3");
    await openHeader(page, "zh-CN");
    await page.getByRole("link", { name: m.navSignIn("zh-CN") }).click();
    await expect(page).toHaveURL(
      `/zh-cn/sign-in?redirect_to=${encodeURIComponent("/zh-cn/records?page_size=3")}`,
    );
    const provider = page.getByRole("link", {
      name: m.signInContinue({ provider: "Discord" }, "zh-CN"),
    });
    const destination = "/zh-cn/records?page_size=3";
    await expect(provider).toHaveAttribute(
      "href",
      `http://127.0.0.2:${API_PORT}/v1/auth/discord?locale=zh-CN&redirect_to=${encodeURIComponent(destination)}`,
    );
  });

  test("shows the callback's error and keeps the retry destination", async ({ page }) => {
    await page.goto("/sign-in?auth_error=cancelled&redirect_to=/builds");
    await expect(page.getByRole("alert")).toHaveText(m.signInErrorCancelled("en"));
    await expect(
      page.getByRole("link", { name: m.signInContinue({ provider: "Discord" }, "en") }),
    ).toHaveAttribute("href", /redirect_to=%2Fbuilds$/);
  });

  test("refuses to send the visitor to another site after sign-in", async ({ page }) => {
    await page.goto("/sign-in?redirect_to=//evil.example/");
    await expect(
      page.getByRole("link", { name: m.signInContinue({ provider: "Discord" }, "en") }),
    ).toHaveAttribute("href", /redirect_to=%2F$/);
  });

  test("links the policies before sign-in", async ({ page }) => {
    await page.goto("/zh-cn/sign-in");
    await expect(page.getByRole("link", { name: m.termsTitle("zh-CN") })).toHaveAttribute(
      "href",
      "/zh-cn/terms",
    );
    await expect(page.getByRole("link", { name: m.privacyTitle("zh-CN") })).toHaveAttribute(
      "href",
      "/zh-cn/privacy",
    );
  });

  test("moves between settings pages from the overview and sidebar", async ({ page, context }) => {
    await signInAs(context, "member");
    // Phone width, where the sidebar is a sheet that must open without JavaScript.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/zh-cn/settings");
    await page.getByRole("link", { name: m.settingsCredits("zh-CN") }).click();
    await expect(page).toHaveURL("/zh-cn/settings/credits");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(m.settingsCredits("zh-CN"));
    await page.getByRole("button", { name: m.settingsMenu("zh-CN") }).click();
    const nav = page.getByRole("navigation", { name: m.navSettings("zh-CN") });
    await expect(nav.getByRole("link", { name: m.settingsCredits("zh-CN") })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await nav.getByRole("link", { name: m.settingsPreferences("zh-CN") }).click();
    await expect(page.getByRole("region", { name: m.titleBaseline("zh-CN") })).toBeVisible();
    await page
      .getByRole("navigation", { name: m.settingsBreadcrumbs("zh-CN") })
      .getByRole("link", { name: m.navSettings("zh-CN") })
      .click();
    await expect(page).toHaveURL("/zh-cn/settings");
  });

  test("can enable and disable indexing without JavaScript", async ({ page, context }) => {
    await signInAs(context, "member");
    await page.goto("/settings/connections");
    const discord = page.getByRole("region", { name: m.settingsDiscord("en") });
    const toggle = discord.getByRole("checkbox", { name: m.indexingTitle("en") });
    await toggle.check();
    await discord.getByRole("button", { name: m.settingsSave("en") }).click();
    await expect(toggle).toBeChecked();
    await toggle.uncheck();
    await discord.getByRole("button", { name: m.settingsSave("en") }).click();
    await expect(toggle).not.toBeChecked();
  });

  for (const [prefix, locale] of [
    ["", "en"],
    ["/zh-cn", "zh-CN"],
  ] as const) {
    test(`title preference saved in settings controls search guidance in ${locale}`, async ({
      page,
      context,
    }) => {
      await signInAs(context, "member");
      // The fixture API keeps each session's choice, so start from the catalogue default.
      const choose = async (value: string) => {
        await page.goto(`${prefix}/settings/preferences`);
        const titles = page.getByRole("region", { name: m.titleBaseline(locale) });
        await titles.getByRole("combobox").selectOption(value);
        await titles.getByRole("button", { name: m.settingsSave(locale) }).click();
      };
      await choose("default");
      await page.goto(`${prefix}/search`);
      await expect(page.getByText("NOT restriction:", { exact: false })).toHaveCount(0);
      await choose("21");
      await page.goto(`${prefix}/search?q=door`);
      await expect(
        page.getByRole("link", { name: "Slimeful Copper Bolt 5×5 · Copper Bolt", exact: true }),
      ).toBeVisible();
      await expect(
        page.getByText('NOT restriction:"No Slime Blocks"', { exact: true }),
      ).toBeVisible();
    });
  }

  test("opens notifications from the narrow account menu", async ({ page, context }) => {
    await signInAs(context, "member");
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/zh-cn/builds");
    await openHeader(page, "zh-CN");
    await page.getByRole("button", { name: "Copper Fan" }).click();
    await page.getByRole("link", { name: m.settingsNotifications("zh-CN"), exact: true }).click();
    await expect(page).toHaveURL("/zh-cn/notifications");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(
      m.settingsNotifications("zh-CN"),
    );
  });

  test("signs out from the account menu", async ({ page, context }) => {
    await signInAs(context, "member");
    await page.goto("/zh-cn/builds");
    await openHeader(page, "zh-CN");
    await page.getByRole("button", { name: "Copper Fan" }).click();
    await page.getByRole("button", { name: m.navSignOut("zh-CN") }).click();
    await expect(page).toHaveURL("/zh-cn/builds");
    await openHeader(page, "zh-CN");
    await expect(page.getByRole("link", { name: m.navSignIn("zh-CN") })).toBeVisible();
  });
});

test("a settings page with its sidebar passes axe", async ({ page, context }) => {
  await signInAs(context, "member");
  await page.goto("/settings/preferences");
  await expect(page).toPassAxe();
});

test("sign-in, terms and the account menu pass axe", async ({ page, context }) => {
  await page.goto("/sign-in?auth_error=provider_unavailable");
  await expect(page).toPassAxe();
  await signInAs(context, "pending");
  await page.goto("/terms");
  await expect(page).toPassAxe();
  await page.goto("/builds");
  await openHeader(page, "en");
  await page.getByRole("button", { name: "New Member" }).click();
  await expect(page.getByRole("button", { name: m.navSignOut("en") })).toBeVisible();
  await expect(page).toPassAxe();
});

test("a signed-in visitor skips sign-in", async ({ request }) => {
  const cookies = { Cookie: "__Host-squid_session=member; squid_csrf=fixture-csrf" };
  const signIn = await request.get("/sign-in?redirect_to=/builds", {
    headers: cookies,
    maxRedirects: 0,
  });
  expect(signIn.status()).toBe(302);
  expect(signIn.headers().location).toBe("/builds");
  expect(signIn.headers()["cache-control"]).toBe("private, no-store");
});
