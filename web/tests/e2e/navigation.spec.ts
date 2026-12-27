import * as m from "@/locales/messages.gen";
import { shareSessionWithIslands, signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

test("keeps the visitor's place in a filtered listing across its pages", async ({
  context,
  page,
}) => {
  await page.goto("/builds?kind=door");
  const position = page.getByRole("navigation", { name: m.listPosition("en") });
  const next = position.getByRole("link", { name: m.listPositionNext("en") });
  await page.locator("a[data-card-link][href='/builds/5']").click();
  await expect(position).toContainText(m.listPositionCount({ current: "19", total: "21" }, "en"));

  await next.click();
  await expect(page).toHaveURL("/builds/4");
  // Copper Bolt is on the listing's second page.
  await expect(next).toHaveAttribute("href", "/builds/1");
  await expect(page).toPassAxe();
  await next.click();
  await expect(page).toHaveURL("/builds/1");
  await expect(position).toContainText(m.listPositionCount({ current: "21", total: "21" }, "en"));
  await expect(next).toBeDisabled();
  // Going back restores the place on the listing page that build was opened from.
  await page.goBack();
  await expect(position).toContainText(m.listPositionCount({ current: "20", total: "21" }, "en"));
  await page.goForward();
  await position.getByRole("link", { name: m.listPositionBack("en") }).click();
  await expect(page).toHaveURL("/builds?kind=door&page=2");
  await expect(page.getByRole("main").locator("a[href='/builds/1']").first()).toBeFocused();

  // Nothing was listed in a new tab.
  const direct = await context.newPage();
  await direct.goto("/builds/1");
  await expect(direct.getByRole("heading", { level: 1 })).toBeVisible();
  await expect(direct.getByRole("navigation", { name: m.listPosition("en") })).toBeHidden();
});

test("reaches pages and actions by keyboard until single-letter shortcuts are turned off", async ({
  context,
  page,
}) => {
  await signInAs(context, "member");
  await shareSessionWithIslands(page, "member");
  await page.goto("/builds");
  // The listener loads after the page; its list of destinations shows that it is ready.
  const hints = page.locator("[popover=manual]").filter({ hasText: m.favouritesTitle("en") });
  await expect(async () => {
    await page.keyboard.press("g");
    await expect(hints).toBeVisible({ timeout: 1000 });
  }).toPass();
  await page.keyboard.press("Escape");
  await expect(hints).toBeHidden();

  await page.keyboard.press("j");
  await expect(page.locator("a[data-card-link][href='/builds/1']")).toBeFocused();
  await page.keyboard.press("j");
  await expect(page.locator("a[data-card-link][href='/builds/2']")).toBeFocused();
  await page.keyboard.press("k");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL("/builds/1");

  // An action opens its own dialog after the search closes.
  await page.keyboard.press("ControlOrMeta+k");
  const search = page.getByRole("searchbox", { name: m.searchTitle("en") });
  await expect(search).toBeFocused();
  await search.fill("#2");
  await expect(
    page.getByRole("link", { name: m.submissionBuildNumber({ id: 2 }, "en") }),
  ).toHaveAttribute("href", "/builds/2");
  await search.fill(m.collectionsAddAction("en"));
  await page
    .getByRole("listitem")
    .getByRole("button", { name: m.collectionsAddAction("en") })
    .click();
  await expect(page.getByRole("dialog", { name: m.navSearch("en") })).toBeHidden();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();

  await page.keyboard.press("/");
  await expect(page.getByRole("searchbox").first()).toBeFocused();
  await page.keyboard.type("gr");
  await expect(page).toHaveURL("/builds/1");
  // Escape leaves the field, so the next letters are shortcuts again.
  await page.keyboard.press("Escape");
  await expect(page.locator("input:focus")).toHaveCount(0);
  await page.keyboard.press("g");
  await page.keyboard.press("n");
  await expect(page).toHaveURL("/notifications");

  await page.getByRole("button", { name: m.shortcutsTitle("en") }).click();
  const help = page.getByRole("dialog", { name: m.shortcutsTitle("en") });
  await expect(help.getByText(m.favouritesTitle("en"))).toBeVisible();
  await expect(page).toPassAxe();
  await help.getByRole("button", { name: m.shortcutsOff("en") }).click();
  await expect(page.locator("body")).toHaveAttribute("data-shortcuts", "off");
  await page.keyboard.press("g");
  await page.keyboard.press("b");
  await expect(hints).toBeHidden();
  await expect(page).toHaveURL("/notifications");
  // Ctrl+K stays on, and offers the build opened earlier.
  await page.keyboard.press("ControlOrMeta+k");
  await expect(page.getByRole("link", { name: /Thunderbolt/ })).toHaveAttribute(
    "href",
    "/builds/1",
  );
});
