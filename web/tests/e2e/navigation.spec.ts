import * as m from "@/locales/messages.gen";
import { expect, test } from "@tests/support/test";

test("keeps the visitor's place in a filtered listing across its pages", async ({
  context,
  page,
}) => {
  await page.goto("/builds?kind=door");
  const position = page.getByRole("navigation", { name: m.listPosition("en") });
  const next = position.getByRole("link", { name: m.listPositionNext("en") });
  await page.locator("a[data-card-link][href='/builds/1']").click();
  await expect(position).toContainText(m.listPositionCount({ current: "1", total: "3" }, "en"));
  await expect(position.getByRole("link", { name: m.listPositionPrevious("en") })).toBeDisabled();

  await next.click();
  await expect(page).toHaveURL("/builds/2");
  // Build 3 is on the listing's second page.
  await expect(next).toHaveAttribute("href", "/builds/3");
  await expect(page).toPassAxe();
  await next.click();
  await expect(page).toHaveURL("/builds/3");
  await position.getByRole("link", { name: m.listPositionBack("en") }).click();
  await expect(page).toHaveURL("/builds?kind=door&page=2");
  await expect(page.getByRole("main").locator("a[href='/builds/3']").first()).toBeFocused();

  // Nothing was listed in a new tab.
  const direct = await context.newPage();
  await direct.goto("/builds/1");
  await expect(direct.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(direct.getByRole("navigation", { name: m.listPosition("en") })).toBeHidden();
});
