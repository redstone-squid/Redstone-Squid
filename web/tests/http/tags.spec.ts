import { expect, test } from "@playwright/test";

test("a stale slug or another kind's path redirects to the tag's page", async ({ request }) => {
  for (const path of ["/restrictions/old-name", "/patterns/zero-tick"]) {
    const response = await request.get(path, { maxRedirects: 0 });
    expect(response.status(), path).toBe(308);
    expect(response.headers().location, path).toBe("/restrictions/zero-tick");
  }
  expect((await request.get("/restrictions/missing")).status()).toBe(404);
});
