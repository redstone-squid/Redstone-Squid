import { expect, test } from "@playwright/test";

test("a query the API rejects answers 400 with the reason", async ({ request }) => {
  const response = await request.get("/search?q=syntax:error");
  expect(response.status()).toBe(400);
  expect(await response.text()).toContain("Check the search syntax and try again.");
});
