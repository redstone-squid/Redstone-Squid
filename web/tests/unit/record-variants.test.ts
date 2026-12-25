import { fireEvent, render, screen } from "@testing-library/svelte";
import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, beforeAll, expect, it } from "vitest";
import RecordVariants from "@/features/catalogue/records/RecordVariants.svelte";
import type { CatalogueName, RecordVariants as Variants } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

const apiBaseUrl = "https://api.test";
const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterAll(() => server.close());

const target = (id: number, name: string) => ({
  record_id: id,
  criterion: "smallest" as const,
  catalogue_name: {
    inline: name,
    formal: { first_line: name, second_line: null },
  } satisfies CatalogueName,
});

it("loads a record's variants when a menu opens and links each at the same version", async () => {
  let version: string | null = null;
  server.use(
    http.get(`${apiBaseUrl}/v1/records/5/variants`, ({ request }) => {
      version = new URL(request.url).searchParams.get("version");
      return HttpResponse.json({
        sizes: [],
        orientations: [],
        patterns: [],
        restrictions: [
          { value: "flush", name: "Flush", record: null },
          {
            value: "full-seamless",
            name: "Full Seamless",
            record: target(6, "Smallest 3x3 Door"),
            selected: true,
          },
          {
            value: "semi-seamless",
            name: "Semi Seamless",
            record: target(7, "Smallest Semi Seamless 3x3 Door"),
            replaces: ["Full Seamless"],
          },
        ],
      } satisfies Variants);
    }),
  );
  render(RecordVariants, {
    record: { record_id: 5, edition: "Java", build_kind: "door", contenders: null },
    scope: "up_to_date",
    apiBaseUrl,
  });
  expect(version).toBeNull();

  // jsdom has no popovers, so send the event that opening one fires.
  const menu = screen.getByLabelText(m.recordsFilterRestrictions(), {
    selector: "[role=dialog]",
  });
  await fireEvent(menu, Object.assign(new Event("toggle"), { newState: "open" }));
  const option = (name: RegExp) => screen.findByRole("link", { name, hidden: true });
  expect(await option(/^Full Seamless/)).toHaveAttribute(
    "href",
    "/records/java/6-smallest-3x3-door?version=up_to_date",
  );
  expect(await option(/^Semi Seamless/)).toHaveAttribute(
    "href",
    "/records/java/7-smallest-semi-seamless-3x3-door?version=up_to_date",
  );
  expect(await option(/^Flush/)).not.toHaveAttribute("href");
  expect(version).toBe("up_to_date");
});
