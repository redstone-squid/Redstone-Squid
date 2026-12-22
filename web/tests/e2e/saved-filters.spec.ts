import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

test("a default saved filter opens from the header and leaves the plain address alone", async ({
  page,
  context,
}) => {
  await signInAs(context, "member");
  await page.goto("/builds?kind=door");
  await page.getByRole("button", { name: m.savedFilters("en") }).click();
  await page.getByRole("link", { name: m.savedFiltersSave("en") }).click();
  await page.getByLabel(m.savedFiltersName("en")).fill("Just doors");
  await page.getByRole("checkbox").check();
  await expect(page).toPassAxe();
  await page.getByRole("button", { name: m.savedFiltersSubmit("en"), exact: true }).click();
  await expect(page).toHaveURL("/builds?kind=door");

  const header = page.getByRole("banner").getByRole("link", { name: m.navBuilds("en") });
  await page.goto("/builds");
  await expect(page).toHaveURL("/builds");
  await expect(header).toHaveAttribute("href", "/builds?kind=door");

  await page.goto("/me/filters");
  await expect(page).toPassAxe();
  await page.getByRole("link", { name: /^Edit/ }).click();
  await page.goto(`${page.url()}/open`);
  await expect(page).toHaveURL("/builds?kind=door");
  await page.goBack();
  await page.getByRole("button", { name: m.savedFiltersDelete("en") }).click();
  await expect(page.getByText(m.savedFiltersEmpty("en"))).toBeVisible();
  await expect(header).toHaveAttribute("href", "/builds");
});
