import { render, screen, within } from "@testing-library/svelte";
import { expect, it } from "vitest";
import OpeningRegions from "@/features/catalogue/records/OpeningRegions.svelte";
import type { HeldRegion, OpeningGrid } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

const name = {
  inline: "Smallest door",
  formal: { first_line: "Smallest door", second_line: null },
};
const held = (domain: OpeningGrid): HeldRegion => ({
  region: { domain, resolution: {}, configurations: [] },
  volume: null,
});
const record = (regions: HeldRegion[]) => ({
  record_id: 1,
  catalogue_name: name,
  edition: "Java" as const,
  release: null,
  criterion: "smallest" as const,
  contenders: {
    category: "Door" as const,
    edition: "Java" as const,
    opening: "8x8x1",
    pattern_slug: ["regular"],
  },
  opening_regions: { regions, builds: [] },
});

it("shows the sizes nearest this record and keeps every other one", () => {
  const squares = Array.from({ length: 12 }, (_, index) =>
    held({ origin: [index + 1, index + 1, 1] }),
  );
  render(OpeningRegions, { record: record(squares) });

  const [nearby] = screen.getAllByRole("table");
  if (nearby === undefined) throw new Error("Missing the nearby sizes");
  const sizes = within(nearby).getAllByRole("rowheader");
  expect(sizes.map((size) => /\d+×\d+/u.exec(size.textContent)?.[0])).toEqual([
    "6×6",
    "7×7",
    "8×8",
    "9×9",
    "10×10",
  ]);
  expect(within(nearby).getByText(m.recordsRegionThisRecord()).closest("th")).toHaveTextContent(
    "8×8",
  );
  expect(within(nearby).getByRole("link", { name: "7×7" })).toHaveAttribute(
    "href",
    "/records/java/at/7x7?pattern=regular",
  );
  expect(screen.getByRole("table", { name: m.recordAllSizes(), hidden: true })).toBeInTheDocument();
});

it("leaves out a table that only repeats this record", () => {
  render(OpeningRegions, { record: record([held({ origin: [8, 8, 1] })]) });
  expect(screen.queryByRole("table")).toBeNull();
});
