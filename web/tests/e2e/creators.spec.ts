import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

// Fixture accounts in tests/fixtures/api.ts.
const creator = "/accounts/00000000-0000-4000-8000-000000000007";
const hidden = "/accounts/00000000-0000-4000-8000-000000000008";
const merged = "/accounts/00000000-0000-4000-8000-000000000009";

test("introduces a creator, then their records and builds", async ({ page }) => {
  await page.goto(creator);
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 1, name: "Space Builder" })).toBeVisible();
  await expect(main.getByText("they/them")).toBeVisible();

  const counts = main.getByRole("navigation", { name: m.creatorRelated("en") });
  await expect(
    counts.getByRole("link", { name: `${m.creatorRelatedPast("en")} 2` }),
  ).toHaveAttribute("href", "#records-past");

  // The display name is not repeated as another credited name.
  const about = main.getByRole("region", { name: m.creatorAbout("en") });
  await expect(about.getByRole("link", { name: "SB" })).toHaveAttribute("href", "/creators/SB");
  await expect(about.getByRole("link", { name: "Space Builder" })).toHaveCount(0);

  const records = main.getByRole("region", { name: m.creatorRecordsHeld("en") });
  await expect(records.getByRole("link").first()).toHaveAttribute("href", /^\/records\/11/);
  await expect(records.getByText(m.creatorRecordsPast({ count: 2 }, "en"))).toBeVisible();
  // Six records show; the rest wait behind a disclosure so the list stays short.
  await expect(
    records.getByRole("link", { name: /Fastest Smallest/ }).filter({ visible: true }),
  ).toHaveCount(6);
  await records.getByText(m.creatorRecordsMore({ count: 2 }, "en")).click();
  await expect(
    records.getByRole("link", { name: /Fastest Smallest/ }).filter({ visible: true }),
  ).toHaveCount(8);

  // Unlinked names open their credited-name page; linked people open their account.
  const collaborators = main.getByRole("region", { name: m.creatorCollaborators("en") });
  await expect(collaborators.getByRole("link", { name: "CircuitSage" })).toHaveAttribute(
    "href",
    "/creators/CircuitSage",
  );
  await expect(collaborators.getByRole("link", { name: "Copper Fan" })).toHaveAttribute(
    "href",
    "/accounts/00000000-0000-4000-8000-000000000010",
  );
  await expect(collaborators.getByText(m.creatorSharedBuilds({ count: 3 }, "en"))).toBeVisible();

  const activity = main.getByRole("region", { name: m.creatorActivity("en") });
  await expect(
    activity.getByText(m.creatorBusiestYearValue({ year: "2024", count: 5 }, "en")),
  ).toBeVisible();

  const builds = main.getByRole("region", { name: m.navBuilds("en") });
  await builds.getByRole("link", { name: m.creatorViewTable("en") }).click();
  await expect(page).toHaveURL(`${creator}?view=table`);
  await expect(builds.getByRole("table")).toBeVisible();
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", "noindex,follow");
  await expect(page).toPassAxe();
});

test("sends anonymous visitors to sign in before following", async ({ page }) => {
  await page.goto(`/zh-cn${creator}`);
  await expect(page.getByRole("link", { name: m.creatorFollow("zh-CN") })).toHaveAttribute(
    "href",
    `/zh-cn/sign-in?redirect_to=${encodeURIComponent(`/zh-cn${creator}`)}`,
  );
});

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

test("says a hidden profile is hidden without listing its builds", async ({ page }) => {
  await page.goto(hidden);
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 1, name: m.creatorHidden("en") })).toBeVisible();
  await expect(main.getByRole("region", { name: m.navBuilds("en") })).toHaveCount(0);
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", "noindex,follow");
});

test("redirects a merged account to the account it joined", async ({ request }) => {
  const response = await request.get(`/zh-cn${merged}?view=table`, { maxRedirects: 0 });
  expect(response.status()).toBe(308);
  expect(response.headers().location).toBe(`/zh-cn${creator}?view=table`);
});

test.describe("credited names", () => {
  test("hands a name over to the account that owns all its credits", async ({ request }) => {
    const response = await request.get("/zh-cn/creators/Space%20Builder", { maxRedirects: 0 });
    expect(response.status()).toBe(302);
    expect(response.headers().location).toBe(`/zh-cn${creator}`);
    // Claims can change who owns the name, so no cache may keep the redirect.
    expect(response.headers()["cache-control"]).toContain("no-store");
  });

  test("sends another spelling of a name to the credited one", async ({ request }) => {
    const response = await request.get("/creators/circuitsage?view=table", { maxRedirects: 0 });
    expect(response.status()).toBe(308);
    expect(response.headers().location).toBe("/creators/CircuitSage?view=table");
  });

  test("asks anonymous visitors to sign in before claiming", async ({ page }) => {
    await page.goto("/creators/CircuitSage");
    const main = page.getByRole("main");
    await expect(main.getByRole("heading", { level: 1, name: "CircuitSage" })).toBeVisible();
    // Names are not followed; accounts are.
    await expect(main.getByRole("link", { name: m.creatorFollow("en") })).toHaveCount(0);
    await expect(main.getByRole("link", { name: m.creditedNameClaim("en") })).toHaveAttribute(
      "href",
      `/sign-in?redirect_to=${encodeURIComponent("/creators/CircuitSage?claim=1")}`,
    );
    await expect(page).toPassAxe();
  });
});

test("opens the claim checklist for a signed-in visitor", async ({ context, page }) => {
  await signInAs(context, "member");
  await page.goto("/creators/CircuitSage?claim=1");
  const claim = page.getByRole("region", { name: m.creatorClaimTitle("en") });
  await expect(claim.getByRole("checkbox")).not.toBeChecked();
  await expect(page).toPassAxe();
});

test("sends an empty claim back with its error", async ({ request }) => {
  const response = await request.post("/creators/CircuitSage?claim=1", {
    headers: { Cookie: "__Host-squid_session=member; squid_csrf=fixture-csrf" },
    form: { action: "claim" },
  });
  expect(response.status()).toBe(422);
  expect(await response.text()).toContain(m.creditedNameClaimNone("en"));
});

test.describe("claiming a credited name with JavaScript disabled", () => {
  test.use({ javaScriptEnabled: false });

  test("requests the chosen credits and shows the claim as pending", async ({ context, page }) => {
    await signInAs(context, "member");
    await page.goto("/creators/CircuitSage");
    await page.getByRole("link", { name: m.creditedNameClaim("en") }).click();
    await expect(page).toHaveURL("/creators/CircuitSage?claim=1#claim");

    await page
      .getByRole("region", { name: m.creatorClaimTitle("en") })
      .getByRole("checkbox")
      .check();
    await page.getByRole("button", { name: m.creatorClaimSubmit("en") }).click();
    // The browser keeps the form's #claim through the redirect; the form itself is gone.
    await expect(page).toHaveURL(/\/creators\/CircuitSage(#claim)?$/);
    await expect(page.getByText(m.creditedNamePending({ count: 1 }, "en"))).toBeVisible();
    // Every unowned credit is now asked for, so there is nothing left to claim.
    await expect(page.getByRole("link", { name: m.creditedNameClaim("en") })).toHaveCount(0);
  });
});
