import * as m from "@/locales/messages.gen";
import { shareSessionWithIslands, signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

test("a favourite reaches the favourites page and comes back after undo", async ({
  page,
  context,
}) => {
  await signInAs(context, "member");
  await shareSessionWithIslands(page, "member");
  await page.goto("/builds/1");
  const star = page.getByRole("button", { name: m.favouritesAdd("en"), exact: true });
  // Hydrated, the star saves from the browser; the save must land before the next page reads it.
  await expect(page.locator("astro-island[ssr]").filter({ has: star })).toHaveCount(0);
  const saved = page.waitForResponse(
    (response) => response.request().method() === "PUT" && response.url().endsWith("/favourites/1"),
  );
  await star.click();
  await expect(page.getByRole("button", { name: m.favouritesAdded("en") })).toBeVisible();
  await saved;

  await page.goto("/me/favourites");
  const main = page.getByRole("main");
  await expect(main.getByText(m.favouritesCount({ count: 1 }, "en"))).toBeVisible();
  await expect(main.getByRole("link", { name: /Copper Bolt 5×5/ })).toBeVisible();
  await expect(page).toPassAxe();

  await main.getByRole("button", { name: /Thunderbolt/ }).click();
  await expect(page.getByRole("status").filter({ hasText: "Thunderbolt" })).toHaveCount(1);
  await expect(main.getByText(m.favouritesEmpty("en"))).toBeVisible();

  await main.getByRole("button", { name: m.commonUndo("en") }).click();
  await expect(page).toHaveURL("/me/favourites");
  await expect(main.getByRole("link", { name: /Copper Bolt 5×5/ })).toBeVisible();
});
