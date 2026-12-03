import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

// Fixture accounts in tests/fixtures/api.ts.
const creator = "/creators/00000000-0000-4000-8000-000000000007";
const hidden = "/creators/00000000-0000-4000-8000-000000000008";
const merged = "/creators/00000000-0000-4000-8000-000000000009";

test("introduces a creator, then their records and builds", async ({ page }) => {
  await page.goto(creator);
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 1, name: "Space Builder" })).toBeVisible();
  await expect(main.getByText("they/them")).toBeVisible();

  const counts = main.getByRole("navigation", { name: m.creatorRelated("en") });
  await expect(
    counts.getByRole("link", { name: `${m.creatorRelatedPast("en")} 2` }),
  ).toHaveAttribute("href", "#records-past");

  // Other credited names narrow this page's builds; the display name is not repeated.
  const about = main.getByRole("region", { name: m.creatorAbout("en") });
  await expect(about.getByRole("link", { name: "SB" })).toHaveAttribute(
    "href",
    `${creator}?name=SB#builds`,
  );
  await expect(about.getByRole("link", { name: "Space Builder" })).toHaveCount(0);

  const records = main.getByRole("region", { name: m.creatorRecordsHeld("en") });
  await expect(records.getByRole("link").first()).toHaveAttribute("href", /^\/records\/java\/11/);
  await expect(records.getByText(m.creatorRecordsPast({ count: 2 }, "en"))).toBeVisible();
  // Six records show; the rest wait behind a disclosure so the list stays short.
  await expect(
    records.getByRole("link", { name: /Fastest Smallest/ }).filter({ visible: true }),
  ).toHaveCount(6);
  await records.getByText(m.creatorRecordsMore({ count: 2 }, "en")).click();
  await expect(
    records.getByRole("link", { name: /Fastest Smallest/ }).filter({ visible: true }),
  ).toHaveCount(8);

  // Unclaimed names open the name's page; people open theirs.
  const collaborators = main.getByRole("region", { name: m.creatorCollaborators("en") });
  await expect(collaborators.getByRole("link", { name: "CircuitSage" })).toHaveAttribute(
    "href",
    "/credits/CircuitSage",
  );
  await expect(collaborators.getByRole("link", { name: "Copper Fan" })).toHaveAttribute(
    "href",
    "/creators/00000000-0000-4000-8000-000000000010",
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

test("narrows a creator's builds to one name they are credited as", async ({ page, request }) => {
  await page.goto(`${creator}?name=SB`);
  const builds = page.getByRole("region", { name: m.navBuilds("en") });
  await expect(builds.getByText(m.creatorNameFilter({ name: "SB" }, "en"))).toBeVisible();
  await expect(builds.getByText(m.creatorAccountBuildsEmpty("en"))).toBeVisible();
  await expect(builds.getByRole("link", { name: m.creatorNameFilterClear("en") })).toHaveAttribute(
    "href",
    `${creator}#builds`,
  );

  // A name the creator isn't credited as is not a page.
  expect((await request.get(`${creator}?name=CircuitSage`)).status()).toBe(404);
});

test.describe("credited names", () => {
  test("opens a credited name with an encoded comma from a build", async ({ page, request }) => {
    await page.goto("/builds/1");
    const link = page.getByRole("link", { name: "miki._,0826", exact: true });
    await expect(link).toHaveAttribute("href", "/credits/miki._%2C0826");
    await link.click();
    await expect(page.getByRole("heading", { level: 1, name: "miki._,0826" })).toBeVisible();

    const localized = await request.get("/zh-cn/credits/miki._%2C0826/", { maxRedirects: 0 });
    expect(localized.status()).toBe(200);
    const literalEscape = await request.get("/zh-cn/credits/miki._%252C0826");
    expect(literalEscape.status()).toBe(404);
  });

  test("keeps a name's page when one creator owns all its credits", async ({ page }) => {
    await page.goto("/credits/Space%20Builder");
    const owners = page.getByRole("region", {
      name: m.creditedNameOwners({ name: "Space Builder" }, "en"),
    });
    await expect(owners.getByRole("link", { name: "Space Builder" })).toHaveAttribute(
      "href",
      `${creator}?name=Space+Builder#builds`,
    );
    await expect(page.getByRole("link", { name: m.creditedNameClaim("en") })).toHaveCount(0);
  });

  test("leaves creator pages to accounts", async ({ request }) => {
    expect((await request.get("/creators/CircuitSage")).status()).toBe(404);
  });

  test("sends another spelling of a name to the credited one", async ({ request }) => {
    const response = await request.get("/credits/circuitsage?view=table", { maxRedirects: 0 });
    expect(response.status()).toBe(308);
    expect(response.headers().location).toBe("/credits/CircuitSage?view=table");
  });

  test("marks an unclaimed name and asks anonymous visitors to sign in", async ({ page }) => {
    await page.goto("/credits/CircuitSage");
    const main = page.getByRole("main");
    await expect(main.getByRole("heading", { level: 1, name: "CircuitSage" })).toBeVisible();
    await expect(main.getByText(m.creditedNameUnclaimed("en"))).toBeVisible();
    // Names are not followed; people are.
    await expect(main.getByRole("link", { name: m.creatorFollow("en") })).toHaveCount(0);
    await expect(main.getByRole("link", { name: m.creditedNameClaim("en") })).toHaveAttribute(
      "href",
      `/sign-in?redirect_to=${encodeURIComponent("/credits/CircuitSage?claim=1")}`,
    );
    await expect(page).toPassAxe();
  });

  test("lists the creators sharing a name", async ({ page }) => {
    await page.goto("/credits/Copper");
    const owners = page.getByRole("region", {
      name: m.creditedNameOwners({ name: "Copper" }, "en"),
    });
    await expect(owners.getByRole("link", { name: "Space Builder" })).toHaveAttribute(
      "href",
      `${creator}?name=Copper#builds`,
    );
    await expect(owners.getByText(m.creditedNameUnowned({ count: 1 }, "en"))).toBeVisible();
    await expect(page.getByText(m.creditedNameUnclaimed("en"))).toHaveCount(0);
  });
});

test("asks a signed-in visitor to confirm the claim", async ({ context, page }) => {
  await signInAs(context, "member");
  await page.goto("/credits/CircuitSage?claim=1");
  const claim = page.getByRole("region", {
    name: m.creatorClaimTitle({ name: "CircuitSage" }, "en"),
  });
  await expect(claim.getByRole("button", { name: m.creatorClaimSubmit("en") })).toBeVisible();
});

test.describe("claiming a credited name with JavaScript disabled", () => {
  test.use({ javaScriptEnabled: false });

  test("claims the whole name and shows the claim as pending", async ({ context, page }) => {
    await signInAs(context, "member");
    await page.goto("/credits/CircuitSage");
    await page.getByRole("link", { name: m.creditedNameClaim("en") }).click();
    await expect(page).toHaveURL("/credits/CircuitSage?claim=1#claim");

    await page.getByRole("button", { name: m.creatorClaimSubmit("en") }).click();
    // The browser keeps the form's #claim through the redirect; the form itself is gone.
    await expect(page).toHaveURL(/\/credits\/CircuitSage(#claim)?$/);
    await expect(page.getByText(m.creditedNamePending("en"))).toBeVisible();
    // Every unowned credit is now asked for, so there is nothing left to claim.
    await expect(page.getByRole("link", { name: m.creditedNameClaim("en") })).toHaveCount(0);
  });
});

// Firefox 1572 crashes when Playwright's named-region queries and axe inspect the same document.
for (const path of [`${creator}?view=table`, `${creator}?name=SB`, "/credits/Copper"]) {
  test(`${path} passes axe`, async ({ page }) => {
    const response = await page.goto(path);
    expect(response?.status()).toBe(200);
    await expect(page).toPassAxe();
  });
}

test("the signed-in claim form passes axe", async ({ context, page }) => {
  await signInAs(context, "member");
  const response = await page.goto("/credits/CircuitSage?claim=1");
  expect(response?.status()).toBe(200);
  await expect(page).toPassAxe();
});
