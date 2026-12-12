import { openHeader } from "@tests/support/header";
import * as m from "@/locales/messages.gen";
import { API_PORT } from "@tests/support/servers";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

// These flows navigate several times in a row. Without reduced motion the pages cross-fade,
// so axe can sample half-faded text and a quick click aborts the transition with a console error.
test.use({ reducedMotion: "reduce" });

test.describe("with JavaScript disabled", () => {
  test.use({ javaScriptEnabled: false });

  test("starts sign-in from the header and keeps the localized destination", async ({ page }) => {
    await page.goto("/zh-cn/records/java?page_size=3");
    await openHeader(page, "zh-CN");
    await page.getByRole("link", { name: m.navSignIn("zh-CN") }).click();
    await expect(page).toHaveURL(
      `/zh-cn/sign-in?redirect_to=${encodeURIComponent("/zh-cn/records/java?page_size=3")}`,
    );
    const provider = page.getByRole("link", {
      name: m.signInContinue({ provider: "Discord" }, "zh-CN"),
    });
    const destination = "/zh-cn/records/java?page_size=3";
    await expect(provider).toHaveAttribute(
      "href",
      `http://127.0.0.2:${API_PORT}/v1/auth/discord?locale=zh-CN&redirect_to=${encodeURIComponent(destination)}`,
    );
  });

  test("refuses to send the visitor to another site after sign-in", async ({ page }) => {
    await page.goto("/sign-in?redirect_to=//evil.example/");
    await expect(
      page.getByRole("link", { name: m.signInContinue({ provider: "Discord" }, "en") }),
    ).toHaveAttribute("href", /redirect_to=%2F$/);
  });

  test("the account menu opens profile settings by keyboard", async ({ page, context }) => {
    await signInAs(context, "member");
    await page.goto("/me/builds");
    await openHeader(page, "en");
    const trigger = page.getByRole("button", { name: "Copper Fan" });
    await trigger.press("Enter");
    const account = page.getByRole("list", { name: m.navAccount("en") });
    await expect(account.getByRole("link", { name: m.accountBuilds("en") })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await page.keyboard.press("Tab");
    await expect(page.getByRole("link", { name: m.navSettings("en") })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL("/settings/profile");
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
