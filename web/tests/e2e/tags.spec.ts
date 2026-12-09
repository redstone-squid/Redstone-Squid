import * as m from "@/locales/messages.gen";
import { patternGroupLabel } from "@/locales/vocabulary.gen";
import { expect, test } from "@tests/support/test";

// Fixture tags from tests/fixtures/tags.ts: Regular, the Full and Semi Seamless family, Zero
// tick, and the community tag Compact.

test("the pattern gallery groups patterns by the rules' sections", async ({ page }) => {
  await page.goto("/patterns");
  const section = page.getByRole("region", {
    name: patternGroupLabel("door_block_arrangement", "en"),
  });
  await expect(section.getByRole("link", { name: "Regular" })).toHaveAttribute(
    "href",
    "/patterns/regular",
  );
  await expect(page).toPassAxe();
});

test("the rulebook shows a family as one row of tiers", async ({ page }) => {
  await page.goto("/restrictions");
  const tiers = page.getByRole("list", { name: m.tagsTiersOf({ family: "Seamless" }, "en") });
  await expect(tiers.getByRole("link")).toHaveText(["Full Seamless", "Semi Seamless"]);
  await expect(page.getByText(m.tagsAppliesTo({ kinds: "Door and Entrance" }, "en"))).toBeVisible();
});

test("filtering by one tier's alias keeps its whole family", async ({ page }) => {
  await page.goto("/restrictions?q=semi+seam");
  const tiers = page.getByRole("list", { name: m.tagsTiersOf({ family: "Seamless" }, "en") });
  await expect(tiers.getByRole("link")).toHaveText(["Full Seamless", "Semi Seamless"]);
  await expect(page.getByRole("link", { name: "Zero tick" })).toHaveCount(0);
  await expect(page.locator('meta[name="robots"]')).toHaveAttribute("content", "noindex,follow");
});

test("a tier's page explains it beside the rest of its family", async ({ page }) => {
  await page.goto("/restrictions/full-seamless");
  await expect(page.getByRole("heading", { level: 1, name: "Full Seamless" })).toBeVisible();
  await expect(
    page.getByText(m.tagsAlsoCounts({ name: "Full Seamless", tiers: "Semi Seamless" }, "en")),
  ).toBeVisible();
  const tiers = page.getByRole("list", { name: m.tagsTiersOf({ family: "Seamless" }, "en") });
  // The page's own tier is not a link to itself.
  await expect(tiers.getByRole("link")).toHaveText(["Semi Seamless"]);
  await expect(
    page.getByRole("link", { name: m.tagsSearchBuilds({ name: "Full Seamless" }, "en") }),
  ).toHaveAttribute("href", "/builds?tag=full-seamless");
  await expect(page).toPassAxe();
});

test("filtering community tags also finds patterns and restrictions", async ({ page }) => {
  await page.goto("/tags?q=re");
  await expect(
    page.getByRole("region", { name: m.tagsPatterns("en") }).getByRole("link", { name: "Regular" }),
  ).toHaveAttribute("href", "/patterns/regular");
});

for (const [prefix, locale] of [
  ["", "en"],
  ["/zh-cn", "zh-CN"],
] as const) {
  test(`a tag link redirects to its kind's page, keeping the query (${locale})`, async ({
    request,
  }) => {
    const official = await request.get(`${prefix}/tags/zero-tick?q=1`, { maxRedirects: 0 });
    expect(official.status()).toBe(302);
    expect(official.headers()["cache-control"]).toBe("no-store");
    expect(official.headers().location).toBe(`${prefix}/restrictions/zero-tick?q=1`);
    const community = await request.get(`${prefix}/tags/compact`, { maxRedirects: 0 });
    expect(community.headers().location).toBe(`${prefix}/tags?q=Compact`);
  });
}

test("a stale slug or another kind's path redirects to the tag's page", async ({ request }) => {
  for (const path of ["/restrictions/old-name", "/patterns/zero-tick"]) {
    const response = await request.get(path, { maxRedirects: 0 });
    expect(response.status(), path).toBe(308);
    expect(response.headers().location, path).toBe("/restrictions/zero-tick");
  }
  expect((await request.get("/restrictions/missing")).status()).toBe(404);
});
