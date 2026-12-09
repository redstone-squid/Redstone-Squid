import { expect, test } from "@playwright/test";
import * as m from "@/locales/messages.gen";

test("answers 404 for a record or edition that does not exist", async ({ request }) => {
  for (const path of ["/records/java/9999", "/records/java/11abc", "/records/pocket"]) {
    expect((await request.get(path)).status()).toBe(404);
  }
});

test("answers 404 past the last page and links back to it", async ({ request }) => {
  const response = await request.get("/records/java?kind=extender&page=3");
  expect(response.status()).toBe(404);
  const html = await response.text();
  expect(html).toContain(m.recordsPastEnd("en"));
  expect(html).toMatch(
    // Svelte puts hydration comments between the link and its text.
    new RegExp(
      `href="/records/java\\?kind=extender"[^>]*>(<!--[^>]*-->)*${m.recordsLastPage({ last: 1 }, "en")}<`,
    ),
  );
});
