import { versionScopeLabel } from "@/locales/vocabulary.gen";
import { expect, test } from "@tests/support/test";

// Fixture records from tests/fixtures/api.ts.
const fastestDoor = "Fastest Smallest 5×5 seamless door";

test("shows a record's classification and holders", async ({ page }) => {
  await page.goto("/records/11-fastest-smallest-observerless-5-5-seamless-door-directional");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(fastestDoor);
  await expect(page.getByText(versionScopeLabel("all_time", "en"))).toBeVisible();
  await expect(page.getByText("Observerless Directional", { exact: true })).toBeVisible();
  const holders = page.getByRole("heading", {
    level: 2,
    name: "Copper Bolt 5×5 · Copper Bolt",
    exact: true,
  });
  await holders.getByRole("link", { name: "Copper Bolt 5×5 · Copper Bolt", exact: true }).click();
  await expect(page).toHaveURL(/\/builds\/1$/);
});

test("renders records in the visitor's locale", async ({ page }) => {
  await page.goto("/zh-cn/records/11");
  await expect(page.locator("html")).toHaveAttribute("lang", "zh-CN");
  await expect(page.getByText(versionScopeLabel("all_time", "zh-CN"))).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Copper Bolt 5×5 · Copper Bolt", exact: true }),
  ).toBeVisible();
  await expect(page).toPassAxe();
});

test("corrects a missing or stale slug, keeping the locale and query", async ({ page }) => {
  for (const path of ["/zh-cn/records/11", "/zh-cn/records/11-old-name"]) {
    await page.goto(`${path}?ref=x`);
    await expect(page).toHaveURL(
      /\/zh-cn\/records\/11-fastest-smallest-observerless-5-5-seamless-door-directional\?ref=x$/,
    );
  }
});

test("answers 404 for a record that does not exist", async ({ request }) => {
  for (const path of ["/records/9999", "/records/11abc"]) {
    expect((await request.get(path)).status()).toBe(404);
  }
});
