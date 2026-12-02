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
  it("shows each region's opening, holder, conditions and exclusions without expanding", () => {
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
  });

  it("folds long partitions behind their count", async () => {
    const region = {
      domain: { origin: [3, 3, 2] as [number, number, number] },
      resolution: {},
      configurations: [],
    };
    const published: DoorRegionAttempt = {
      ...attempt,
      result: {
        status: "exact",
        regions: [1, 2, 3, 4].map((width) => ({
          ...region,
          domain: { origin: [width, 3, 2] as [number, number, number] },
        })),
      },
    };
    render(DoorRegions, {
      listing: {
        items: [{ query: {}, latest: published, published, last_checked_at: checkedAt }],
        holders: [],
        total: 1,
        next: null,
        prev: null,
      },
    });

    expect(screen.getByText("1 × 3 × 2")).not.toBeVisible();
    await fireEvent.click(screen.getByText(m.recordsRegionCount({ count: 4 })));
    expect(screen.getByText("1 × 3 × 2")).toBeVisible();
  });

  it("explains why the latest analysis published nothing new", () => {
    const entry = { latest: attempt, published: null, last_checked_at: checkedAt };
    const named = (inline: string) => ({
      formal: { first_line: inline, second_line: null },
      inline,
    });
    render(DoorRegions, {
      listing: {
        items: [
          {
            ...entry,
            query: { orientation: "Skydoor" },
            category_name: named("Skydoors"),
            latest: { ...attempt, result: { status: "timed_out" } },
            published: {
              ...attempt,
              result: {
                status: "exact",
                regions: [{ domain: { origin: [3, 3, 1] }, resolution: {}, configurations: [] }],
              },
            },
          },
          {
            ...entry,
            query: { edition: "Bedrock" },
            category_name: named("Bedrock doors"),
            latest: { ...attempt, result: { status: "unsupported" } },
          },
          {
            ...entry,
            query: { orientation: "Trapdoor" },
            category_name: named("Trapdoors"),
            published: attempt,
          },
        ],
        holders: [],
        total: 3,
        next: null,
        prev: null,
      },
    });

    const preserved = screen.getByText("Skydoors").closest("li");
    if (preserved === null) throw new Error("Missing preserved result");
    expect(within(preserved).getByText(m.recordsRegionTimedOut())).toBeVisible();
    expect(within(preserved).getByText(m.recordsRegionPrevious())).toBeVisible();
    const unsupported = screen.getByText("Bedrock doors").closest("li");
    if (unsupported === null) throw new Error("Missing unsupported result");
    expect(within(unsupported).getByText(m.recordsRegionUnsupported())).toBeVisible();
    expect(within(unsupported).getByText(m.recordsRegionAllTimeBedrock())).toBeVisible();
    expect(within(unsupported).queryByText(m.recordsRegionPrevious())).toBeNull();
    const exact = screen.getByText("Trapdoors").closest("li");
    if (exact === null) throw new Error("Missing exact result");
    expect(within(exact).getByText(m.recordsRegionNoHolder())).toBeVisible();
  });
});
