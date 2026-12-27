import { expect, test } from "@playwright/test";
import * as m from "@/locales/messages.gen";

test("answers 404 for a record or edition that does not exist", async ({ request }) => {
  for (const path of ["/records/java/9999", "/records/java/11abc", "/records/pocket"]) {
    expect((await request.get(path)).status()).toBe(404);
  }
});

test("shows a record over many sizes, in size order, at its current address", async ({
  request,
}) => {
  const response = await request.get("/records/java/spans/5-old-name");
  expect(new URL(response.url()).pathname).toBe("/records/java/spans/5-smallest-3-high-door");
  const html = await response.text();
  const positions = ["2 to 5 wide", "6 wide", "7 wide and up"].map((size) => html.indexOf(size));
  expect(positions).toEqual(positions.toSorted((a, b) => a - b));
  expect(positions).not.toContain(-1);
  expect(html).toContain("40 + 20n");
  expect((await request.get("/records/java/spans/9999")).status()).toBe(404);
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
