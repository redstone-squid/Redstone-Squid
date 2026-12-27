import { render, screen, within } from "@testing-library/svelte";
import { describe, expect, it } from "vitest";
import OpeningRegions from "@/features/catalogue/records/OpeningRegions.svelte";
import type { DoorWinningRegion, PublicBuildSummary } from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";

describe("opening regions", () => {
  it("shows each region's opening, holder, conditions and exclusions without expanding", () => {
    const regions: DoorWinningRegion[] = [
      {
        domain: {
          origin: [3, 4, 1],
          steps: [
            { delta: [2, 0, 0], last: null },
            { delta: [0, 1, 0], last: 5 },
          ],
        },
        conditions: [
          {
            terms: [
              [[2, 0, 0], 1],
              [[0, 1, 0], -2],
              [[0, 0, 0], 1],
            ],
            sign: -1,
          },
          {
            terms: [
              [[0, 0, 1], -3],
              [[0, 0, 0], 7],
            ],
            sign: 1,
          },
        ],
        excluded_lines: [{ origin: [3, 5, 1], steps: [{ delta: [2, 0, 0], last: 2 }] }],
        resolution: { holder_ids: [7] },
        configurations: [[7, null]],
      },
      {
        domain: { origin: [5, 5, 1] },
        resolution: { holder_ids: [42] },
        configurations: [],
      },
    ];
    const copper = {
      id: 7,
      catalogue_name: {
        formal: { first_line: "Copper door", second_line: null },
        inline: "Copper door",
      },
      preview: null,
    } as PublicBuildSummary;
    const vague = {
      ...copper,
      id: 8,
      catalogue_name: {
        ...copper.catalogue_name,
        inline: "Vague door",
        formal: { first_line: "Vague door", second_line: null },
      },
    };
    render(OpeningRegions, { regions: { regions, builds: [copper], unsettled: [vague] } });

    const opening = m.recordsRegionRanged({
      opening: "(2n+3) × (m+4)",
      bounds: formatList([
        m.recordsRegionUnbounded({ variable: "n" }),
        m.recordsRegionBounded({ variable: "m", maximum: 5 }),
      ]),
    });
    const region = screen.getByText(opening).closest("li");
    if (region === null) throw new Error("Missing published region");
    expect(within(region).getByRole("link", { name: "Copper door" })).toHaveAttribute(
      "href",
      "/builds/7",
    );
    expect(
      within(region).getByText(
        m.recordsRegionConditions({ conditions: formatList(["w² − 2h + 1 < 0", "−3d + 7 > 0"]) }),
      ),
    ).toBeVisible();
    // Exclusions take their own variable, since n already belongs to the region.
    expect(
      within(region).getByText(
        m.recordsRegionExcept({
          opening: m.recordsRegionRanged({
            opening: "(2t+3) × 5",
            bounds: m.recordsRegionBounded({ variable: "t", maximum: 2 }),
          }),
        }),
      ),
    ).toBeVisible();
    expect(screen.getByText("5 × 5")).toBeVisible();
    expect(screen.getByText(m.recordsRegionNoHolder())).toBeVisible();
    expect(screen.getByText(m.recordsRegionUnsettled({ count: 1 }))).toBeVisible();
    expect(screen.getByText("Vague door")).toBeVisible();
  });

  it("shows every size and marks this record's", () => {
    const region = { resolution: {}, configurations: [] };
    render(OpeningRegions, {
      regions: {
        regions: [1, 2, 3, 4].map((width) => ({
          ...region,
          domain: { origin: [width, 3, 2] as [number, number, number] },
        })),
        builds: [],
      },
      current: "4x3x2",
    });

    expect(screen.getByText("1 × 3 × 2")).toBeVisible();
    const here = screen.getByText("4 × 3 × 2").closest("li");
    if (here === null) throw new Error("Missing this record's size");
    expect(within(here).getByText(m.recordsRegionThisRecord())).toBeVisible();
    expect(screen.getAllByText(m.recordsRegionThisRecord())).toHaveLength(1);
  });
});
