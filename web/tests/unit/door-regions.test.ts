import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { describe, expect, it } from "vitest";
import DoorRegions from "@/features/catalogue/DoorRegions.svelte";
import type { DoorRegionAttempt, DoorRegionPage } from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";

const checkedAt = "2026-01-02T00:00:00Z";
const attempt: DoorRegionAttempt = {
  run_id: 1,
  rules_revision_id: 1,
  input_generation: 1,
  version_id: null,
  captured_at: checkedAt,
  checked_at: checkedAt,
  snapshot_digest: null,
  result: { status: "exact", regions: [] },
  retired: false,
};

describe("published door regions", () => {
  it("explains the opening, its exclusions and conditions, and links the public holder", async () => {
    const published: DoorRegionAttempt = {
      ...attempt,
      result: {
        status: "exact",
        regions: [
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
              { terms: [[[0, 0, 1], 3]], sign: 1 },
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
        ],
      },
    };
    const listing: DoorRegionPage = {
      items: [
        {
          query: { edition: "Java", orientation: "Door" },
          category_name: {
            formal: { first_line: "Expandable doors", second_line: null },
            inline: "Expandable doors",
          },
          version_label: "Java 1.21.1",
          latest: published,
          last_checked_at: checkedAt,
          published,
        },
      ],
      holders: [
        {
          build_id: 7,
          author_name: null,
          catalogue_name: {
            formal: { first_line: "Copper door", second_line: null },
            inline: "Copper door",
          },
          creators: [],
          preview: null,
        },
      ],
      total: 1,
      next: null,
      prev: null,
    };
    render(DoorRegions, { listing });

    expect(screen.getByText("Expandable doors")).toBeVisible();
    expect(screen.getByText("Java 1.21.1")).toBeVisible();
    await fireEvent.click(screen.getByText(m.recordsRegionCount({ count: 2 })));
    const region = screen.getByText("(3+2n) × (4+m) × 1").closest("li");
    if (region === null) throw new Error("Missing published region");
    expect(
      within(region).getByText(
        formatList([
          m.recordsRegionUnbounded({ variable: "n" }),
          m.recordsRegionBounded({ variable: "m", maximum: 5 }),
        ]),
      ),
    ).toBeVisible();
    expect(
      within(region).getByText(
        m.recordsRegionConditions({ conditions: formatList(["w^2 − 2h + 1 < 0", "3d > 0"]) }),
      ),
    ).toBeVisible();
    expect(
      within(region).getByText(
        m.recordsRegionExcept({
          opening: "(3+2n) × 5 × 1",
          bounds: m.recordsRegionBounded({ variable: "n", maximum: 2 }),
        }),
      ),
    ).toBeVisible();
    expect(within(region).getByRole("link", { name: "Copper door" })).toHaveAttribute(
      "href",
      "/builds/7",
    );
    expect(screen.getByText("5 × 5 × 1")).toBeVisible();
    expect(screen.getByText(m.recordsRegionNoHolder())).toBeVisible();
  });

  it("distinguishes preserved regions, unverified comparisons, and exact empty results", () => {
    const entry = { latest: attempt, published: null, last_checked_at: checkedAt };
    render(DoorRegions, {
      listing: {
        items: [
          {
            ...entry,
            query: { orientation: "Skydoor" },
            latest: { ...attempt, result: { status: "timed_out" } },
            published: {
              ...attempt,
              result: {
                status: "exact",
                regions: [
                  {
                    domain: { origin: [3, 3, 1] },
                    resolution: {},
                    configurations: [],
                  },
                ],
              },
            },
          },
          { ...entry, query: { edition: "Bedrock" }, latest: { ...attempt, result: null } },
          { ...entry, query: { orientation: "Trapdoor" }, published: attempt },
        ],
        holders: [],
        total: 3,
        next: null,
        prev: null,
      },
    });

    expect(screen.getByText("Skydoor")).toBeVisible();
    expect(screen.getByText(m.recordsRegionPrevious())).toBeVisible();
    expect(screen.getByText(m.recordsRegionAllTime({ edition: "Bedrock" }))).toBeVisible();
    expect(screen.getByText(m.recordsRegionUnavailable())).toBeVisible();
    const exact = screen.getByText("Trapdoor").closest("li");
    if (exact === null) throw new Error("Missing exact result");
    expect(within(exact).getByText(m.recordsRegionNoHolder())).toBeVisible();
  });
});
