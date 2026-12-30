import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

// Fixture accounts in tests/fixtures/api.ts.
const creator = "/creators/00000000-0000-4000-8000-000000000007";

test.describe("with JavaScript disabled", () => {
  test.use({ javaScriptEnabled: false });

  test("follows and unfollows a creator through the page's forms", async ({ context, page }) => {
    await signInAs(context, "member");
    await page.goto(creator);
    await page.getByRole("button", { name: m.creatorFollow("en") }).click();
    const following = page.getByRole("button", { name: m.creatorFollowing("en") });
    await expect(following).toHaveAttribute("aria-pressed", "true");
    await expect(page).toHaveURL(creator);

    await following.click();
    await expect(page.getByRole("button", { name: m.creatorFollow("en") })).toBeVisible();
  });
});

test.describe("asking to be credited with JavaScript disabled", () => {
  test.use({ javaScriptEnabled: false });

  test("asks to be credited and shows the request as pending", async ({ context, page }) => {
    await signInAs(context, "member");
    await page.goto("/credits/CircuitSage");
    await page.getByRole("link", { name: m.creditedNameClaim("en") }).click();
    await expect(page).toHaveURL("/credits/CircuitSage?claim=1#claim");

    await page.getByRole("button", { name: m.creditedNameRequestSubmit("en") }).click();
    // The browser keeps the form's #claim through the redirect; the form itself is gone.
    await expect(page).toHaveURL(/\/credits\/CircuitSage(#claim)?$/);
    await expect(page.getByText(m.creditedNamePending("en"))).toBeVisible();
    // Every unowned credit is now asked for, so there is nothing left to claim.
    await expect(page.getByRole("link", { name: m.creditedNameClaim("en") })).toHaveCount(0);

    await page.getByRole("link", { name: m.creatorClaims("en") }).click();
    await expect(page).toHaveURL("/settings/profile#claims");
    await expect(
      page.getByRole("list", { name: m.creatorClaims("en") }).getByRole("link"),
    ).toHaveText(["CircuitSage"]);
  });
});

test("narrows a creator's builds in place, staying on their page", async ({ page }) => {
  await page.goto(creator);
  const main = page.getByRole("main");
  await main
    .getByRole("navigation", { name: m.buildsKind("en") })
    .getByRole("link", { name: "Door" })
    .click();
  await expect(page).toHaveURL(`${creator}?kind=door`);

  const search = main.getByRole("searchbox", { name: m.navSearchBuilds("en") });
  // Before the filters hydrate, Enter would load the page and lose focus.
  await expect(page.locator("astro-island[ssr]").filter({ has: search })).toHaveCount(0);
  await search.fill("piston");
  await search.press("Enter");
  await expect(page).toHaveURL(`${creator}?kind=door&q=piston`);
  await expect(search).toBeFocused();
});
