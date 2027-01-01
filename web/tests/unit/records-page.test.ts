import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { describe, expect, it } from "vitest";
import OpeningFilter from "@/features/catalogue/filters/OpeningFilter.svelte";
import RecordCategoryTable from "@/features/catalogue/records/RecordCategoryTable.svelte";
import RecordSeriesCards from "@/features/catalogue/records/RecordSeriesCards.svelte";
import RecentHolderChanges from "@/features/catalogue/records/RecentHolderChanges.svelte";
import RecordReleases from "@/features/catalogue/records/RecordReleases.svelte";
import RecordScopePicker from "@/features/catalogue/records/RecordScopePicker.svelte";
import RecordCriterionPicker from "@/features/catalogue/records/RecordCriterionPicker.svelte";
import RecordsPage from "@/features/catalogue/records/RecordsPage.svelte";
import { openingLabel } from "@/features/catalogue/filters/door-opening";
import { HOLDER_LIMIT } from "@/features/catalogue/records/presentation";
import {
  readRecordsState,
  recordsFilterQuery,
  recordsRoute,
} from "@/features/catalogue/records/records-route";
import type {
  PublicRecordSummary,
  RecordHolderChange,
  RecordListPage,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import {
  buildKindLabel,
  openingShapeLabel,
  recordCriterionLabel,
  versionScopeLabel,
} from "@/locales/vocabulary.gen";
import { recordFixtures } from "@/workbench/fixtures";

const threeByThree = "opening=3x3";

describe("records page", () => {
  it("falls back to all-time doors of any size for missing or unknown query values", () => {
    expect(
      readRecordsState(
        "Java",
        new URLSearchParams(
          "kind=lamp&version=%2Fsoon&sort=x&tag=&tag=flush&restriction_match=x" +
            "&criterion=first&criterion=most&criterion=smallest",
        ),
      ),
    ).toEqual({
      listing: "records",
      q: "",
      measurements: [],
      edition: "Java",
      kind: "door",
      version: "all_time",
      view: "series",
      record_criteria: ["smallest"],
      opening: "",
      door_orientation: null,
      extender_direction: null,
      flight: null,
      patterns: [],
      pattern_match: "any",
      restrictions: [],
      restriction_match: "all",
      tags: ["flush"],
      creators: [],
      creator_match: "any",
      attachments: [],
      sort: "catalogue",
    });
  });

  it("compares one criterion in series, smallest by default, and any criteria in the grid", () => {
    const state = (query: string) => readRecordsState("Java", new URLSearchParams(query));
    expect(state("").record_criteria).toEqual(["smallest"]);
    expect(state("criterion=first&criterion=fastest").record_criteria).toEqual(["fastest"]);
    expect(state("view=table").record_criteria).toEqual([]);
    expect(state("view=table&criterion=first&criterion=fastest").record_criteria).toEqual([
      "fastest",
      "first",
    ]);
  });

  it("lists every kind in the grid on the All tab, without door filters", () => {
    const state = readRecordsState(
      "Java",
      new URLSearchParams("kind=all&view=series&opening=3x3&door_type=door"),
    );
    expect(state).toMatchObject({ kind: null, view: "grid", record_criteria: [], opening: "" });
    expect(recordsFilterQuery(state)).toMatchObject({
      build_kind: undefined,
      opening: undefined,
      door_orientation: undefined,
    });
  });

  it("passes the opening on as typed, and only for doors", () => {
    const state = (query: string) => readRecordsState("Java", new URLSearchParams(query));
    expect(state("opening=+nx(n%2B1),+n>=3+").opening).toBe("nx(n+1), n>=3");
    expect(recordsFilterQuery(state("opening=3x3")).opening).toBe("3x3");
    expect(recordsFilterQuery(state("")).opening).toBeUndefined();
    expect(state("kind=extender&opening=3x3").opening).toBe("");
  });

  it("writes expressions with multiplication signs and names shapes", () => {
    expect(openingLabel("nx(n+1), n>=3")).toBe("n×(n+1), n≥3");
    expect(openingLabel("3 x 3 X 2")).toBe("3×3×2");
    expect(openingLabel("wide")).toBe(openingShapeLabel("wide"));
  });

  it("puts each record under its criterion and leaves missing criteria empty", () => {
    const [record] = recordFixtures();
    if (!record) throw new Error("The workbench needs a record fixture.");
    render(RecordCategoryTable, {
      records: [{ ...record, criterion: "fastest", holders: [] }],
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
      expect.stringMatching(/^\/records\/java\/\d+-/),
    );
  });

  it("stacks holders by their creators and counts those past the limit", () => {
    const [record] = recordFixtures();
    const holder = record?.holders[0];
    if (!record || !holder) throw new Error("The workbench needs a held record fixture.");
    const mention = { ...holder, given_name: holder.given_name ?? null };
    render(RecordCategoryTable, {
      records: [
        {
          ...record,
          criterion: "fastest",
          holders: Array.from({ length: HOLDER_LIMIT + 2 }, (_, index) => ({
            ...mention,
            build_id: mention.build_id + index,
          })),
        },
      ],
      criteria: ["fastest"],
      caption: "Records",
    });

    const [cell] = screen.getAllByRole("cell");
    if (!cell) throw new Error("The category row needs a criterion cell.");
    const builds = within(cell)
      .getAllByRole("link")
      .filter((link) => link.getAttribute("href")?.startsWith("/builds/"));
    expect(builds.map((link) => link.getAttribute("href"))).toEqual(
      Array.from(
        { length: HOLDER_LIMIT },
        (_, index) => `/builds/${String(mention.build_id + index)}`,
      ),
    );
    for (const creator of holder.creators) {
      expect(within(cell).getAllByRole("link", { name: creator.name })).toHaveLength(HOLDER_LIMIT);
    }
    expect(within(cell).getByText(m.recordMoreHolders({ count: 2 }))).toBeVisible();
  });

  const listing = (items: PublicRecordSummary[]): RecordListPage => ({
    items,
    total: items.length,
    next: null,
    prev: null,
    start: 0,
    pages: items.length > 0 ? 1 : 0,
    multi_size_records: {},
  });

  it("clears every filter from the empty state", () => {
    const url = new URL(`https://catalogue.invalid/records/java?${threeByThree}&tag=flush&page=2`);
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: listing([]),
      criteria: [],
      pagination: {},
    });

    expect(screen.getByText(m.recordsNoMatch())).toBeVisible();
    expect(screen.getByRole("link", { name: m.recordsClearFilters() })).toHaveAttribute(
      "href",
      "/records/java",
    );
  });

  const release = (version_id: number, patch: number) => ({
    version_id,
    major: 1,
    minor: 21,
    patch,
  });
  const editions = [
    {
      edition: "Java" as const,
      searchable_scopes: ["all_time", "up_to_date", "1.21.7"],
      aliases: [{ key: "up_to_date", release: release(7, 7) }],
      releases: [release(7, 7), release(6, 6)],
    },
    {
      edition: "Bedrock" as const,
      searchable_scopes: ["all_time"],
      aliases: [],
      releases: [release(9, 50)],
    },
  ];

  it("picks a version of either edition, keeping the filters from the first page", async () => {
    const url = new URL(
      "https://catalogue.invalid/records/java?kind=extender&version=1.21.6&page=2",
    );
    render(RecordScopePicker, { url, edition: "Java", scope: "1.21.6", editions });

    expect(
      screen.getByRole("button", {
        name: m.recordsScopeCurrent({ edition: m.recordsEditionJava(), version: "1.21.6" }),
      }),
    ).toBeInTheDocument();
    // The popover is closed, which hides its contents from role queries.
    const link = (name: string) =>
      screen.getByRole("link", { name: new RegExp(`^${name}`), hidden: true });
    expect(link(versionScopeLabel("up_to_date"))).toHaveAttribute(
      "href",
      "/records/java?kind=extender&version=up_to_date",
    );
    expect(link("1.21.6")).toHaveAttribute("aria-current", "true");

    // Hydrated, the edition switches the list in place, and a release there is one load away.
    await fireEvent.click(
      screen.getByRole("radio", { name: m.recordsEditionBedrock(), hidden: true }),
    );
    expect(link(versionScopeLabel("all_time"))).toHaveAttribute(
      "href",
      "/records/bedrock?kind=extender",
    );
    expect(link("1.21.50")).toHaveAttribute(
      "href",
      "/records/bedrock?kind=extender&version=1.21.50",
    );
  });

  it("lists an edition's releases under their minor version, marking the current one", () => {
    const url = new URL(
      "https://catalogue.invalid/records/java/releases?kind=extender&version=1.21.6",
    );
    render(RecordReleases, {
      url,
      releases: {
        edition: "Java",
        searchable_scopes: ["all_time"],
        aliases: [],
        releases: [
          release(7, 7),
          release(6, 6),
          release(4, 4),
          { version_id: 3, major: 1, minor: 20, patch: 1 },
        ],
      },
    });

    const minor = screen.getByRole("region", { name: "1.21" });
    expect(within(minor).getByRole("link", { name: "1.21.6" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "1.20.1" })).toHaveAttribute(
      "href",
      "/records/java?kind=extender&version=1.20.1",
    );
    expect(screen.getByRole("link", { name: "1.21.4" })).toHaveAttribute(
      "href",
      "/records/java?kind=extender&version=1.21.4",
    );
    expect(screen.getByRole("link", { name: m.recordsReleasesBack() })).toHaveAttribute(
      "href",
      "/records/java?kind=extender&version=1.21.6",
    );
  });

  it("names the replaced record only when the new holder beat it", () => {
    const change = (id: number, value: number): RecordHolderChange => ({
      record_id: id,
      catalogue_name: {
        formal: { first_line: `Fastest ${String(id)}×3 door`, second_line: null },
        inline: `Fastest ${String(id)}×3 door`,
      },
      edition: "Java",
      criterion: "fastest",
      build_kind: "door",
      published_at: "2026-09-01T00:00:00Z",
      holder_build_ids: [id],
      previous_holder_build_ids: [1],
      kind: "broken",
      metrics: { opening_time: { value, unit: "game_ticks", display: `${String(value)} gt` } },
      previous_metrics: { opening_time: { value: 10, unit: "game_ticks", display: "10 gt" } },
      holders: [],
      previous_holders: [],
    });
    const { unmount } = render(RecentHolderChanges, { changes: [change(7, 8)] });
    expect(screen.getByRole("link", { name: "Fastest 7×3 door" })).toHaveAttribute(
      "href",
      "/records/java/7-fastest-7-3-door",
    );
    expect(
      screen.getByText(m.recordsChangeValue({ value: "8 gt", previous: "10 gt" })),
    ).toBeVisible();
    expect(screen.getByText(m.recordsChangeReplacing())).toBeVisible();
    unmount();

    render(RecentHolderChanges, { changes: [change(8, 12)] });
    expect(screen.getByText("12 gt")).toBeVisible();
    expect(screen.getByText(m.recordsChangeNowHeldBy())).toBeVisible();
    expect(screen.queryByText(m.recordsChangeReplacing())).toBeNull();
  });

  it("keeps a typed opening in its field and links each suggestion with its builds", () => {
    const url = new URL(
      "https://catalogue.invalid/records/java?opening=4%2Bx4%2B&tag=flush&page=3",
    );
    const nav = recordsRoute("Java").at(url);
    render(OpeningFilter, {
      label: m.doorOpeningLabel(),
      opening: readRecordsState("Java", url.searchParams).opening,
      choices: ["3x3", "nx(n+1)", "wide"],
      error: "Write limits such as n>=3.",
      form: nav.form(["opening"], { page: null }),
      href: (opening: string | null) => nav.update({ opening, page: null }),
    });

    // jsdom keeps native popovers closed. Inspect the panel contents directly.
    const panel = screen.getByRole("dialog", { hidden: true });
    panel.removeAttribute("popover");
    expect(screen.getByRole("textbox", { name: m.doorOpeningLabel() })).toHaveValue("4+x4+");
    expect(
      within(screen.getByRole("dialog")).getByText("Write limits such as n>=3."),
    ).toBeVisible();
    const picks = screen.getByRole("navigation", { name: m.doorOpeningLabel() });
    expect(
      within(picks).getByRole("link", {
        name: "n×(n+1)",
      }),
    ).toHaveAttribute("href", "/records/java?opening=nx%28n%2B1%29&tag=flush");
    expect(within(picks).getByRole("link", { name: m.doorOpeningAny() })).toHaveAttribute(
      "href",
      "/records/java?tag=flush",
    );
  });

  it("shows every kind in the table only", () => {
    const [record] = recordFixtures();
    if (!record) throw new Error("The workbench needs a record fixture.");
    const url = new URL("https://catalogue.invalid/records/java?kind=all");
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: listing([{ ...record, build_kind: "extender", criterion: "fastest", holders: [] }]),
      criteria: ["first", "fastest"],
      pagination: {},
    });

    expect(screen.getByRole("link", { name: m.recordsKindAll() })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: buildKindLabel("door") })).toHaveAttribute(
      "href",
      "/records/java",
    );
    // An extender has no first record, so its cell under that column is empty.
    const headers = screen.getAllByRole("columnheader").map((header) => header.textContent.trim());
    expect(headers.slice(1)).toEqual(
      (["fastest", "first"] as const).map((criterion) => recordCriterionLabel(criterion)),
    );
  });

  it("offers no clearing outside the filtered door tab", () => {
    const url = new URL("https://catalogue.invalid/records/java?kind=utility");
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: listing([]),
      criteria: [],
      pagination: {},
    });

    expect(screen.queryByRole("link", { name: m.recordsClearFilters() })).toBeNull();
  });
  const sized = (
    record_id: number,
    series_id: number,
    width: number,
    holders: PublicRecordSummary["holders"],
  ): PublicRecordSummary => {
    const [record] = recordFixtures();
    if (!record) throw new Error("The workbench needs a record fixture.");
    const name = `Smallest ${String(width)}×${String(width)} seamless door`;
    return {
      ...record,
      record_id,
      catalogue_name: { formal: { first_line: name, second_line: null }, inline: name },
      criterion: "smallest",
      category_id: record_id,
      series_id,
      series_name: {
        formal: { first_line: `Door ${String(series_id)}`, second_line: null },
        inline: `Door ${String(series_id)}`,
      },
      metrics: { volume: { value: width * 40, unit: "blocks", display: String(width * 40) } },
      holder_build_ids: holders.map((holder) => holder.build_id),
      holders,
      door_opening: { width, height: width, depth: 1 },
    };
  };

  it("heads a series with several sizes and names a lone record's whole category", () => {
    const holder = recordFixtures()[0]?.holders[0];
    if (!holder) throw new Error("The workbench needs a held record fixture.");
    const lone = sized(3, 3, 3, [holder]);
    render(RecordSeriesCards, {
      records: [sized(1, 1, 2, [holder, { ...holder, build_id: 99 }]), sized(2, 1, 3, []), lone],
    });

    const series = screen.getByRole("region", { name: "Door 1" });
    // A shared record gets a card per holder, each leading to the record.
    const shared = within(series).getAllByRole("link", { name: "2×2" });
    expect(shared).toHaveLength(2);
    for (const card of shared) {
      expect(card).toHaveAttribute("href", "/records/java/1-smallest-2-2-seamless-door");
    }
    expect(within(series).getByText(m.recordsSeriesShared())).toBeVisible();
    expect(within(series).getByText(m.recordNoneYet())).toBeVisible();
    expect(screen.queryByRole("region", { name: "Door 3" })).toBeNull();
    expect(screen.getByRole("link", { name: lone.category_name.formal.first_line })).toBeVisible();
  });

  it("gives each frontier point a card under its size", () => {
    const holder = recordFixtures()[0]?.holders[0];
    if (!holder) throw new Error("The workbench needs a held record fixture.");
    const point = (volume: number, timings: number[], holder_ids: number[]) => ({
      volume,
      timings,
      holder_ids,
      tied_ids: [],
    });
    const record = sized(1, 1, 2, [holder, { ...holder, build_id: 99 }]);
    render(RecordSeriesCards, {
      records: [
        {
          ...record,
          criterion: "frontier",
          metrics: {},
          frontier: {
            points: [point(80, [20, 10], [holder.build_id]), point(120, [20, 6], [99])],
          },
        },
      ],
    });

    const cards = screen.getAllByRole("listitem");
    expect(cards).toHaveLength(2);
    expect(within(cards[1] ?? document.body).getByText(/4 gt faster/)).toBeVisible();
    // A lone record's run is labelled with its whole category.
    expect(screen.getByText(record.category_name.formal.first_line)).toBeVisible();
  });

  it("assumes two restrictions, except in searches and once any are picked", () => {
    const applied = (query: string) =>
      recordsFilterQuery(readRecordsState("Java", new URLSearchParams(query)));
    const assumed = ["not-locational", "not-directional"];
    expect(applied("")).toMatchObject({ restriction_slug: assumed, restriction_match: "exact" });
    for (const search of ["q=copper", "creator=4", "tag=silent"])
      expect(applied(search)).toMatchObject({
        restriction_slug: undefined,
        restriction_match: undefined,
      });
    expect(applied("restriction=flush")).toMatchObject({
      restriction_slug: ["flush"],
      restriction_match: undefined,
    });
  });

  it("switches criterion from the table, keeping the filters", () => {
    const url = new URL("https://catalogue.invalid/records/java?view=table&door_type=door&page=2");
    render(RecordCriterionPicker, {
      url,
      state: readRecordsState("Java", url.searchParams),
      criteria: ["smallest", "fastest", "frontier"],
    });

    const choices = screen.getByRole("navigation", { name: m.recordsCriterion() });
    expect(
      within(choices)
        .getAllByRole("link", { hidden: true })
        .map((link) => [link.getAttribute("href"), link.getAttribute("aria-current")]),
    ).toEqual([
      ["/records/java?door_type=door", null],
      ["/records/java?door_type=door&criterion=fastest", null],
      ["/records/java?door_type=door&criterion=frontier", null],
      ["/records/java?view=table&door_type=door", "true"],
    ]);
    expect(screen.getByRole("button", { name: m.recordsCompare() })).toBeVisible();
  });

  it("puts everyday names in front and drops the restrictions the page assumes", () => {
    const url = new URL(
      "https://catalogue.invalid/records/java?restriction=not-locational" +
        "&restriction=not-directional&restriction=full-seamless&restriction=no-observers" +
        "&restriction_match=exact",
    );
    const [record] = recordFixtures();
    if (!record) throw new Error("The workbench needs a record fixture.");
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: listing([
        {
          ...record,
          criterion: "smallest",
          category_name: {
            formal: {
              first_line: "Full Seamless 3x3 Door",
              second_line: "No Observers, No Pistons, Not Locational, Not Directional",
            },
            inline: "Full Seamless 3x3 Door",
          },
        },
      ]),
      criteria: ["smallest"],
      pagination: {},
    });

    expect(
      screen.getByRole("heading", { name: "Smallest Observerless Full Seamless Doors" }),
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "Observerless Full Seamless 3x3 Door" })).toBeVisible();
    expect(screen.getByText("No Pistons")).toBeVisible();
  });
});
