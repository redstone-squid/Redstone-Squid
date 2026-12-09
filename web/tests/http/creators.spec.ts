import { expect, test } from "@playwright/test";

const creator = "/creators/00000000-0000-4000-8000-000000000007";
const merged = "/creators/00000000-0000-4000-8000-000000000009";

test("redirects a merged account to the account it joined", async ({ request }) => {
  const response = await request.get(`/zh-cn${merged}?view=table`, { maxRedirects: 0 });
  expect(response.status()).toBe(308);
  expect(response.headers().location).toBe(`/zh-cn${creator}?view=table`);
});

test("leaves creator pages to accounts", async ({ request }) => {
  expect((await request.get("/creators/CircuitSage")).status()).toBe(404);
});

test("sends another spelling of a name to the credited one", async ({ request }) => {
  const response = await request.get("/credits/circuitsage?view=table", { maxRedirects: 0 });
  expect(response.status()).toBe(308);
  expect(response.headers().location).toBe("/credits/CircuitSage?view=table");
});

test("has no page for an owner the name doesn't have", async ({ request }) => {
  const response = await request.get("/credits/Copper?owner=00000000-0000-4000-8000-000000000099");
  expect(response.status()).toBe(404);
});
