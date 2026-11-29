import { render, screen, within } from "@testing-library/svelte";
import { describe, expect, it } from "vitest";
import RecordCategoryTable from "@/features/catalogue/RecordCategoryTable.svelte";
import RecordsPage from "@/features/catalogue/RecordsPage.svelte";
import { readRecordsState } from "@/features/catalogue/records-route";
import type { RecordCategoryPage, RecordCategorySummary } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { recordCriterionLabel, versionScopeLabel } from "@/locales/vocabulary.gen";
import { recordFixtures } from "@/workbench/fixtures";

describe("records page", () => {
  it("falls back to all-time doors for missing or unknown query values", () => {
    expect(
      readRecordsState(new URLSearchParams("kind=lamp&scope=soon&sort=x&size=3by3&tag=&tag=flush")),
    ).toEqual({ kind: "door", scope: "all_time", size: null, sort: "catalogue", tags: ["flush"] });
  });

  it("ignores a door size outside the door tab", () => {
    const state = readRecordsState(new URLSearchParams("kind=extender&size=3x3"));
    expect(state.size).toBeNull();
    expect(readRecordsState(new URLSearchParams("size=3x3x2")).size).toBe("3x3x2");
  });

  it("puts each record under its criterion and leaves missing criteria empty", () => {
    const [record] = recordFixtures();
    if (!record) throw new Error("The workbench needs a record fixture.");
    const category: RecordCategorySummary = {
      build_kind: "door",
      category_key: "door:door|3x3|t[]|Door:r[]:p[]",
      catalogue_name: { formal: { first_line: "3×3 door", second_line: null }, inline: "3×3 door" },
      changed_at: record.computed_at,
      records: [{ ...record, criterion: "fastest", metrics: record.metrics ?? {}, holders: [] }],
    };
    render(RecordCategoryTable, {
      categories: [category],
      criteria: ["first", "fastest", "smallest"],
      caption: "Records",
    });

    const headers = screen.getAllByRole("columnheader").map((header) => header.textContent.trim());
    expect(headers.slice(1)).toEqual(
      (["smallest", "fastest", "first"] as const).map((criterion) =>
        recordCriterionLabel(criterion),
      ),
    );
    const [smallest, fastest] = screen.getAllByRole("cell");
    if (!smallest || !fastest) throw new Error("The category row needs criterion cells.");
    expect(smallest.textContent.trim()).toBe("");
    expect(within(fastest).getAllByRole("link")[0]).toHaveAttribute(
      "href",
      expect.stringMatching(/^\/records\/\d+-/),
    );
  });

  const listing = (items: RecordCategorySummary[]): RecordCategoryPage => ({
    items,
    total: items.length,
    next: null,
    prev: null,
    choices: { kinds: { door: 2 }, criteria: [], door_sizes: [{ size: "3x3", categories: 2 }] },
  });

  it("keeps the chosen filters in every link and starts again from the first page", () => {
    const url = new URL("https://catalogue.invalid/records?size=3x3&tag=flush&page=2");
    render(RecordsPage, {
      url,
      state: readRecordsState(url.searchParams),
      listing: listing([]),
      changes: [
        {
          record_id: 7,
          catalogue_name: {
            formal: { first_line: "Fastest 3×3 door", second_line: null },
            inline: "Fastest 3×3 door",
          },
          criterion: "fastest",
          build_kind: "door",
          published_at: "2026-09-01T00:00:00Z",
          holder_build_ids: [2],
          previous_holder_build_ids: [1],
          kind: "broken",
          metrics: { opening_time: { value: 8, unit: "game_ticks", display: "8 gt" } },
          previous_metrics: { opening_time: { value: 10, unit: "game_ticks", display: "10 gt" } },
          holders: [],
          previous_holders: [],
        },
      ],
      prevHref: null,
      nextHref: null,
    });

    expect(screen.getByRole("link", { name: "3×3" })).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("link", { name: versionScopeLabel("up_to_date") })).toHaveAttribute(
      "href",
      "/records?size=3x3&tag=flush&scope=up_to_date",
    );
    expect(
      screen.getByRole("link", { name: m.recordsRemoveTag({ tag: "flush" }) }),
    ).toHaveAttribute("href", "/records?size=3x3");
    const recent = screen.getByRole("list", { name: m.recordsRecentChanges() });
    expect(within(recent).getByRole("link", { name: "Fastest 3×3 door" })).toHaveAttribute(
      "href",
      "/records/7-fastest-3-3-door",
    );
    expect(
      within(recent).getByText(m.recordsChangeValue({ value: "8 gt", previous: "10 gt" })),
    ).toBeVisible();
    expect(within(recent).getByText(m.recordsChangeReplacing())).toBeVisible();
    expect(screen.getByText(m.recordsNoMatch())).toBeVisible();
    expect(screen.getByRole("link", { name: m.recordsClearFilters() })).toHaveAttribute(
      "href",
      "/records",
    );
  });

  it("offers neither door sizes nor clearing outside the filtered door tab", () => {
    const url = new URL("https://catalogue.invalid/records?kind=utility");
    render(RecordsPage, {
      url,
      state: readRecordsState(url.searchParams),
      listing: { ...listing([]), choices: { kinds: {}, criteria: [], door_sizes: [] } },
      changes: [],
      prevHref: null,
      nextHref: null,
    });

    expect(screen.queryByRole("navigation", { name: m.recordsDoorSize() })).toBeNull();
    expect(screen.queryByRole("link", { name: m.recordsClearFilters() })).toBeNull();
  });
});
