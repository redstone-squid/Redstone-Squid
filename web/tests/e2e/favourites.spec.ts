import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

test("anonymous visitors favourite a build through sign-in", async ({ page }) => {
  await page.goto("/builds/1");
  await page.getByRole("link", { name: m.favouritesAdd("en") }).click();
  await expect(page).toHaveURL(/\/sign-in\?redirect_to=%2Fbuilds%2F1$/);
});

test("a favourite reaches the favourites page and comes back after undo", async ({
  page,
  context,
}) => {
  await signInAs(context, "member");
  await page.goto("/builds/1");
  await page.getByRole("button", { name: m.favouritesAdd("en"), exact: true }).click();
  await expect(page.getByRole("button", { name: m.favouritesAdded("en") })).toBeVisible();

  await page.goto("/me/favourites");
  const main = page.getByRole("main");
  await expect(main.getByText(m.favouritesCount({ count: 1 }, "en"))).toBeVisible();
  await expect(main.getByRole("link", { name: /Copper Bolt 5×5/ })).toBeVisible();
  await expect(page).toPassAxe();

  await main.getByRole("button", { name: /Copper Bolt 5×5/ }).click();
  await expect(main.getByRole("status")).toContainText("Copper Bolt 5×5");
  await expect(main.getByText(m.favouritesEmpty("en"))).toBeVisible();

  await main.getByRole("button", { name: m.commonUndo("en") }).click();
  await expect(page).toHaveURL("/me/favourites");
  await expect(main.getByRole("link", { name: /Copper Bolt 5×5/ })).toBeVisible();
});
