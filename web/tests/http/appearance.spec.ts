import { expect, test } from "@playwright/test";

test("the appearance form only returns to pages on this site", async ({ request }) => {
  const response = await request.post("/appearance", {
    form: { theme: "dark", return: "/.//evil.example/records" },
    // Astro's origin check lets same-site browser posts through by this header.
    headers: { "Sec-Fetch-Site": "same-origin" },
    maxRedirects: 0,
  });
  expect(response.status()).toBe(303);
  expect(response.headers().location).toBe("/");
});
