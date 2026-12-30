import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, openNavigation, test } from "@tests/support/test";

test("a default saved filter opens from the header and leaves the plain address alone", async ({
  page,
  context,
}) => {
  await signInAs(context, "member");
  await page.goto("/builds?kind=door");
  await page.getByRole("button", { name: m.savedFilters("en") }).click();
  await page.getByRole("link", { name: m.savedFiltersSave("en") }).click();
  const dialog = page.getByRole("dialog", { name: m.savedFiltersNew("en") });
  await dialog.getByLabel(m.savedFiltersName("en")).fill("Just doors");
  await dialog.getByRole("checkbox").check();
  await expect(page).toPassAxe();
  await dialog.getByRole("button", { name: m.savedFiltersSubmit("en"), exact: true }).click();
  // The page underneath stays and picks up the saved filter.
  await expect(dialog).toBeHidden();
  await expect(page).toHaveURL("/builds?kind=door");
  const menu = page.getByRole("button", { name: m.savedFilters("en") });
  await expect(menu).toBeFocused();
  await menu.click();
  await expect(page.getByRole("link", { name: /^Just doors/ })).toBeVisible();

  await page.goto("/builds");
  await expect(page).toHaveURL("/builds");
  const navigation = await openNavigation(page, "en");
  const builds = navigation.getByRole("link", { name: m.navBuilds("en") });
  await expect(builds).toHaveAttribute("href", "/builds?kind=door");

  await page.goto("/me/filters");
  await expect(page).toPassAxe();
  const edit = page.getByRole("link", { name: /^Edit/ });
  await page.goto(`${String(await edit.getAttribute("href"))}/open`);
  await expect(page).toHaveURL("/builds?kind=door");
  await page.goBack();
  await page.getByRole("button", { name: /^Delete: Just doors/ }).click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: m.savedFiltersDelete("en"), exact: true })
    .click();
  await expect(page.getByText(m.savedFiltersEmpty("en"))).toBeVisible();
  await openNavigation(page, "en");
  await expect(builds).toHaveAttribute("href", "/builds");
});
