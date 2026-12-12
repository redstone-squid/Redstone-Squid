import { expect, test } from "@playwright/test";
import * as m from "@/locales/messages.gen";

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
  const path = "/zh-cn/settings/profile?from=account";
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

test("an expired session can read a build and returns to it after signing in", async ({
  request,
}) => {
  const path = "/zh-cn/builds/1";
  const headers = { Cookie: "__Host-squid_session=expired; squid_csrf=fixture-csrf" };
  const build = await request.get(path, { headers });
  expect(build.status()).toBe(200);
  expect(await build.text()).toContain(m.favouritesAdd("zh-CN"));

  const post = await request.post(path, {
    headers,
    form: { favourite: "add", build_id: "1" },
    maxRedirects: 0,
  });
  expect(post.status()).toBe(303);
  expect(post.headers().location).toBe(`/zh-cn/sign-in?redirect_to=${encodeURIComponent(path)}`);
  expect(post.headers()["set-cookie"]).toMatch(
    /__Host-squid_session=[^\n]*Expires=Thu, 01 Jan 1970/,
  );
});

test("an expired session can read a shared collection and sign in to edit", async ({ request }) => {
  const owner = {
    Cookie: "__Host-squid_session=member:shared-collection; squid_csrf=fixture-csrf",
  };
  const created = await request.post("/me/collections", {
    headers: owner,
    form: { title: "Shared collection", visibility: "public" },
    maxRedirects: 0,
  });
  expect(created.status()).toBe(303);
  const edit = created.headers().location ?? "";
  const headers = { Cookie: "__Host-squid_session=expired; squid_csrf=fixture-csrf" };
  const shared = await request.get(edit.replace("?edit=1", ""), { headers });
  expect(shared.status()).toBe(200);
  expect(await shared.text()).toContain("Shared collection");

  for (const response of [
    await request.get(edit, { headers, maxRedirects: 0 }),
    await request.post(edit, { headers, maxRedirects: 0, form: { action: "delete" } }),
  ]) {
    expect(response.status()).toBe(303);
    expect(response.headers().location).toBe(`/sign-in?redirect_to=${encodeURIComponent(edit)}`);
  }
});

test("a valid session gets a new write token after a browser restart", async ({ request }) => {
  const path = "/builds/1";
  const session = "__Host-squid_session=member:restored-write-token";
  const form = { favourite: "add", build_id: "1" };
  const missing = await request.post(path, {
    headers: { Cookie: session },
    form,
    maxRedirects: 0,
  });
  expect(missing.status()).toBe(303);
  expect(missing.headers().location).toBe(
    `/sign-in?redirect_to=${encodeURIComponent(path)}&reauth=1`,
  );
  expect(missing.headers()["set-cookie"]).toBeUndefined();

  const build = await request.get(path, { headers: { Cookie: session } });
  expect(build.status()).toBe(200);
  const token = build.headers()["set-cookie"]?.match(/^squid_csrf=([^;]+)/)?.[1] ?? "";
  expect(token).not.toBe("");
  const headers = { Cookie: `${session}; squid_csrf=${token}` };
  const saved = await request.post(path, { headers, form, maxRedirects: 0 });
  expect(saved.status()).toBe(303);
  expect(saved.headers().location).toBe(path);
  const updated = await request.get(path, { headers });
  expect(await updated.text()).toContain(m.favouritesAdded("en"));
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
  // The schematic viewer compiles WebAssembly and anonymous reports load Turnstile.
  expect(policy).toMatch(
    /script-src 'self' 'wasm-unsafe-eval' https:\/\/challenges\.cloudflare\.com( 'sha256-[^']+')*;/,
  );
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

test("public HTML varies by accepted compression", async ({ request }) => {
  for (const encoding of ["gzip", "gzip;q=0"]) {
    const response = await request.get("/zh-cn/about", {
      headers: { "Accept-Encoding": encoding },
    });
    expect(response.headers().vary).toContain("Accept-Encoding");
    expect(response.headers()["content-encoding"]).toBe(encoding === "gzip" ? "gzip" : undefined);
    expect(await response.text()).toContain('lang="zh-CN"');
  }
});
