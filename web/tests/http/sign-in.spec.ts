import { expect, test } from "@playwright/test";

test("a signed-in visitor skips sign-in", async ({ request }) => {
  const cookies = { Cookie: "__Host-squid_session=member; squid_csrf=fixture-csrf" };
  const signIn = await request.get("/sign-in?redirect_to=/builds", {
    headers: cookies,
    maxRedirects: 0,
  });
  expect(signIn.status()).toBe(302);
  expect(signIn.headers().location).toBe("/builds");
  expect(signIn.headers()["cache-control"]).toBe("private, no-store");
});
