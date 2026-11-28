import { recordCriterionLabel } from "@/locales/vocabulary.gen";
import { expect, test } from "@tests/support/test";

// Fixture records from tests/fixtures/api.ts.
const fastestDoor = "Fastest 5×5 seamless door";

test("shows a record's classification and holders", async ({ page }) => {
  await page.goto("/records/11111111-1111-1111-1111-111111111111");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(fastestDoor);
  await expect(page.getByText(recordCriterionLabel("fastest_smallest", "en"))).toBeVisible();
  const holders = page.getByRole("heading", { level: 2, name: "Copper Bolt" });
  await holders.getByRole("link", { name: "Copper Bolt" }).click();
  await expect(page).toHaveURL(/\/builds\/1$/);
});

test("renders records in the visitor's locale", async ({ page }) => {
  await page.goto("/zh-cn/records/11111111-1111-1111-1111-111111111111");
  await expect(page.locator("html")).toHaveAttribute("lang", "zh-CN");
  await expect(page.getByText(recordCriterionLabel("fastest_smallest", "zh-CN"))).toBeVisible();
  await expect(page.getByRole("link", { name: "Copper Bolt" })).toBeVisible();
  await expect(page).toPassAxe();
});

test("answers 404 for a record that does not exist", async ({ request }) => {
  const response = await request.get("/records/99999999-9999-9999-9999-999999999999");
  expect(response.status()).toBe(404);
});
