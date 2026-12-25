import type { BrowserContext, Page } from "@playwright/test";
import { API_PORT } from "@tests/support/servers";
import { test } from "@tests/support/test";

type Session = "member" | "pending" | "stale" | "moderator" | "admin";

function sessionValue(session: Session): string {
  const { testId, retry, repeatEachIndex } = test.info();
  // The fixture API keeps mutations in memory across attempts.
  return `${session}:${testId}:${retry}:${repeatEachIndex}`;
}

/** Sign the browser in as one of the fixture API's named sessions. */
export async function signInAs(context: BrowserContext, session: Session) {
  // Playwright's Linux WebKit never sends Secure cookies over HTTP, even to 127.0.0.1, so the
  // session can't reach the test servers. Production is HTTPS.
  test.skip(
    context.browser()?.browserType().name() === "webkit",
    "WebKit drops Secure cookies over HTTP",
  );
  await context.addCookies([
    {
      name: "__Host-squid_session",
      value: sessionValue(session),
      domain: "127.0.0.1",
      path: "/",
      secure: true,
      httpOnly: true,
    },
    { name: "squid_csrf", value: "fixture-csrf", domain: "127.0.0.1", path: "/", secure: true },
  ]);
}

/**
 * Send the session to the API from islands too. Tests serve the API from another loopback
 * origin, where browsers keep the site's cookies to themselves; production serves it from the
 * site's own origin, so the cookies go along. The fixture API must allow the extra header.
 */
export async function shareSessionWithIslands(page: Page, session: "member") {
  const cookie = `__Host-squid_session=${sessionValue(session)}; squid_csrf=fixture-csrf`;
  // Browsers refuse a Cookie header set here, so the fixture API reads its own header.
  await page.route(`http://127.0.0.2:${API_PORT}/**`, (route) =>
    route.continue({ headers: { ...route.request().headers(), "x-fixture-cookie": cookie } }),
  );
}
