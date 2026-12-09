import { expect, test } from "@playwright/test";
import * as m from "@/locales/messages.gen";

test("answers 404 past the last page and links back to it", async ({ request }) => {
  const response = await request.get("/builds?page=3");
  expect(response.status()).toBe(404);
  expect(await response.text()).toContain(m.buildsLastPage({ last: 1 }, "en"));
});
