import { z } from "zod";
import * as m from "@/locales/messages.gen";
import { expect, test } from "@tests/support/test";

test("hovering a link prefetches its page", async ({ page, browserName, isMobile }) => {
  test.skip(browserName !== "chromium", "Only Chromium supports speculation rules.");
  test.skip(isMobile, "Touch screens have no hover, and the navigation collapses into a menu.");
  await page.goto("/about");
  const link = page
    .getByRole("navigation", { name: m.navPrimary("en") })
    .getByRole("link", { name: m.navBuilds("en") });
  await link.hover();
  // Moderate eagerness fetches after about 200 ms of hovering, and the page cannot observe it.
  // eslint-disable-next-line playwright/no-wait-for-timeout
  await page.waitForTimeout(1000);
  await link.click();
  await expect(page).toHaveURL("/builds");
  // TypeScript's DOM types do not have deliveryType yet, so read it from the entry's JSON.
  const entry: unknown = await page.evaluate((): unknown =>
    performance.getEntriesByType("navigation")[0]?.toJSON(),
  );
  const delivery = z.object({ deliveryType: z.string() }).parse(entry).deliveryType;
  expect(delivery).toBe("navigational-prefetch");
});

test("shared links show the featured build and credit its creators", async ({ page, request }) => {
  const fallback = "https://squid.test/share-card.png";
  const preview = "https://media.fixture.invalid/build-1.png";
  for (const [path, image, description] of [
    ["/", fallback, m.metaDefaultDescription("en")],
    ["/builds/1", preview, "Created by CircuitSage, 红石猫, and miki._,0826"],
    ["/builds/2", "https://media.fixture.invalid/broken.png", "Created by Space Builder"],
    [
      "/zh-cn/records/java/11",
      preview,
      "由CircuitSage、红石猫和miki._,0826保持 · Observerless Directional",
    ],
  ] as const) {
    await page.goto(path);
    await expect(page.locator('meta[property="og:image"]')).toHaveAttribute("content", image);
    await expect(page.locator('meta[property="og:description"]')).toHaveAttribute(
      "content",
      description,
    );
  }
  const card = await request.get("/share-card.png");
  expect(card.headers()["content-type"]).toContain("image/png");
});
