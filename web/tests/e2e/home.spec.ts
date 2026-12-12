import * as m from "@/locales/messages.gen";
import { expect, test } from "@tests/support/test";

test.use({ reducedMotion: "no-preference" });

// The fixture API lists one smallest 5×5 door, shared by two builds, and no trapdoors.
test("home shows the smallest door at each size, with a pause control", async ({ page }) => {
  await page.goto("/");
  const showcase = page.getByRole("region", { name: m.homeShowcaseTitle("en") });
  const row = showcase.getByRole("list", { name: m.homeShowcaseDoorsNoSlime("en"), exact: true });
  await expect(row.getByRole("link", { name: "5×5", exact: true })).toHaveAttribute(
    "href",
    "/records/java/33-smallest-5-5-seamless-door",
  );
  await showcase.getByRole("button", { name: m.homeShowcasePause("en") }).click();
  await expect(showcase.getByRole("button", { name: m.homeShowcasePlay("en") })).toBeVisible();
  await expect(page).toPassAxe();
  // The pause control needs motion, but Firefox reports a skipped transition on navigation.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await row.getByRole("link", { name: "CircuitSage", exact: true }).click();
  await expect(page).toHaveURL("/credits/CircuitSage");
});
