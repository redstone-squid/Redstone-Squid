import { z } from "zod";
import * as m from "@/locales/messages.gen";
import { expect, test } from "@tests/support/test";

for (const [route, status] of [
  ["/unknown", 404],
  ["/submit", 404],
  ["/zh-cn/submit/1/status", 404],
  ["/account/builds", 404],
  ["/submissions/1/record-preview", 404],
  ["/zh-cn/unknown", 404],
  ["/503", 503],
  ["/zh-cn/503", 503],
] as const) {
  test(`${route} returns ${status}`, async ({ request }) => {
    expect((await request.get(route)).status()).toBe(status);
  });
}

test("rate-limited pages preserve the retry delay and locale", async ({ request }) => {
  const response = await request.get("/zh-cn/records/java/429");
  expect(response.status()).toBe(429);
  expect(response.headers()["retry-after"]).toBe("45");
  expect(await response.text()).toContain(m.errorRateLimited("zh-CN"));
});

test("settings distinguishes expired sessions from lookup failures", async ({ request }) => {
  const path = "/zh-cn/settings?from=account";
  const expired = await request.get(path, {
    headers: { Cookie: "__Host-squid_session=expired" },
    maxRedirects: 0,
  });
  expect(expired.status()).toBe(303);
  expect(expired.headers().location).toBe(`/zh-cn/sign-in?redirect_to=${encodeURIComponent(path)}`);
  const failed = await request.get(path, {
    headers: { Cookie: "__Host-squid_session=outage" },
    maxRedirects: 0,
  });
  expect(failed.status()).toBe(503);
  expect(await failed.text()).toContain(m.errorServiceTitle("zh-CN"));
});

test("a settings POST without a CSRF token renders access denied", async ({ request }) => {
  const response = await request.post("/settings/connections", {
    headers: { Cookie: "__Host-squid_session=member" },
    form: { indexing: "on" },
  });
  expect(response.status()).toBe(403);
  expect(await response.text()).toContain(m.errorForbidden("en"));
});

test("the sitemap lists the indexable home pages during the rebuild", async ({ request }) => {
  const response = await request.get("/sitemap.xml");
  expect(response.ok()).toBe(true);
  const xml = await response.text();
  expect(xml.match(/<loc>[^<]*<\/loc>/g)).toEqual([
    "<loc>https://squid.test/</loc>",
    "<loc>https://squid.test/zh-cn</loc>",
  ]);
});

test("pages forbid framing and scripts that Astro did not emit", async ({ request }) => {
  const response = await request.get("/zh-cn/builds");
  const headers = response.headers();
  const policy = headers["content-security-policy"] ?? "";
  expect(policy).toContain("frame-ancestors 'none'");
  // The schematic viewer compiles WebAssembly; nothing else may relax script-src.
  expect(policy).toMatch(/script-src 'self' 'wasm-unsafe-eval'( 'sha256-[^']+')*;/);
  expect(policy).toContain("report-to csp");
  expect(headers["reporting-endpoints"]).toBe('csp="/telemetry/csp"');
  expect(headers["x-content-type-options"]).toBe("nosniff");
  expect(headers["cross-origin-opener-policy"]).toBe("same-origin");
  expect(headers["permissions-policy"]).toContain("camera=()");
});

test("policy violation reports are accepted and other bodies refused", async ({ request }) => {
  const report = {
    type: "csp-violation",
    age: 0,
    url: "https://squid.test/builds?secret=1",
    body: {
      documentURL: "https://squid.test/builds?secret=1",
      blockedURL: "inline",
      effectiveDirective: "script-src-elem",
      disposition: "enforce",
    },
  };
  const accepted = await request.post("/telemetry/csp", {
    headers: { "Content-Type": "application/reports+json" },
    data: JSON.stringify([report, { type: "deprecation", body: {} }]),
  });
  expect(accepted.status()).toBe(204);
  const fromWebKit = await request.post("/telemetry/csp", {
    headers: { "Content-Type": "application/csp-report" },
    data: JSON.stringify(report),
  });
  expect(fromWebKit.status()).toBe(204);
  const wrongType = await request.post("/telemetry/csp", { data: [report] });
  expect(wrongType.status()).toBe(415);
});

test("security.txt names a contact and expires within a year", async ({ request }) => {
  const response = await request.get("/.well-known/security.txt");
  expect(response.ok()).toBe(true);
  const text = await response.text();
  expect(text).toContain(
    "Contact: https://github.com/redstone-squid/Redstone-Squid/security/advisories/new",
  );
  const expires = Date.parse(/^Expires: (.+)$/m.exec(text)?.[1] ?? "");
  expect(expires).toBeGreaterThan(Date.now());
  expect(expires).toBeLessThan(Date.now() + 365 * 24 * 60 * 60 * 1000);
});

test("hovering a link prefetches its page", async ({ page, browserName, isMobile }) => {
  test.skip(browserName !== "chromium", "Only Chromium supports speculation rules.");
  test.skip(isMobile, "Touch screens have no hover, and the navigation collapses into a menu.");
  await page.goto("/about");
  const link = page
    .getByRole("navigation", { name: m.navPrimary("en") })
    .getByRole("link", { name: m.navRecords("en") });
  await link.hover();
  // Moderate eagerness fetches after about 200 ms of hovering, and the page cannot observe it.
  // eslint-disable-next-line playwright/no-wait-for-timeout
  await page.waitForTimeout(1000);
  await link.click();
  await expect(page).toHaveURL("/records/java");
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
    await expect(page.locator('meta[name="twitter:image"]')).toHaveAttribute("content", image);
    await expect(page.locator('meta[property="og:description"]')).toHaveAttribute(
      "content",
      description,
    );
    await expect(page.locator('meta[name="twitter:description"]')).toHaveAttribute(
      "content",
      description,
    );
  }
  const card = await request.get("/share-card.png");
  expect(card.headers()["content-type"]).toContain("image/png");
});
