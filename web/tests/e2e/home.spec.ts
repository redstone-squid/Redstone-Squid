import * as m from "@/locales/messages.gen";
import { expect, test } from "@tests/support/test";

test.use({ reducedMotion: "no-preference" });

// The fixture API lists one smallest 5×5 door, shared by two builds, and no trapdoors.
test("home shows the smallest door at each size, with a pause control", async ({ page }) => {
  const response = await page.goto("/");
  expect(response?.status()).toBe(200);
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", "index,follow");
  const showcase = page.getByRole("region", { name: m.homeShowcaseTitle("en") });
  await expect(showcase.getByRole("heading", { level: 3 })).toHaveText([
    m.homeShowcaseDoorsNoSlime("en"),
    m.homeShowcaseDoorsNoSlimeObservers("en"),
  ]);
  const row = showcase.getByRole("list", { name: m.homeShowcaseDoorsNoSlime("en"), exact: true });
  await expect(row.getByRole("link", { name: "5×5", exact: true })).toHaveAttribute(
    "href",
    "/records/java/33-smallest-5-5-seamless-door",
  );
  await showcase.getByRole("button", { name: m.homeShowcasePause("en") }).click();
  await expect(showcase.getByRole("button", { name: m.homeShowcasePlay("en") })).toBeVisible();
  await expect(row.getByRole("link", { name: "Space Builder", exact: true })).toBeVisible();
  // The pause control needs motion, but Firefox reports a skipped transition on navigation.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await row.getByRole("link", { name: "CircuitSage", exact: true }).click();
  await expect(page).toHaveURL("/credits/CircuitSage");
});

test("the paused home showcase passes axe", async ({ page }) => {
  const response = await page.goto("/");
  expect(response?.status()).toBe(200);
  await page.getByRole("button", { name: m.homeShowcasePause("en") }).click();
  await expect(page).toPassAxe();
});

test("home shows the showcase in the visitor's locale", async ({ page }) => {
  await page.goto("/zh-cn");
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute(
    "href",
    "https://squid.test/zh-cn",
  );
  await expect(
    page.getByRole("heading", { level: 3, name: m.homeShowcaseDoorsNoSlime("zh-CN") }),
  ).toBeVisible();
});

test("home shows recent record changes independently of records filters", async ({ page }) => {
  await page.goto("/?kind=trapdoor");
  const recent = page.getByRole("list", { name: m.recordsRecentChanges("en") });
  await expect(
    recent.getByText(m.recordsChangeValue({ value: "12 gt", previous: "15 gt" }, "en")),
  ).toBeVisible();
});
