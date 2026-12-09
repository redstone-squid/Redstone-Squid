import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { describe, expect, it } from "vitest";
import OpeningFilter from "@/features/catalogue/OpeningFilter.svelte";
import RecordCategoryTable from "@/features/catalogue/RecordCategoryTable.svelte";
import RecordSeriesList from "@/features/catalogue/RecordSeriesList.svelte";
import RecentHolderChanges from "@/features/catalogue/RecentHolderChanges.svelte";
import RecordReleases from "@/features/catalogue/RecordReleases.svelte";
import RecordScopePicker from "@/features/catalogue/RecordScopePicker.svelte";
import RecordsPage from "@/features/catalogue/RecordsPage.svelte";
import { openingLabel } from "@/features/catalogue/door-opening";
import { HOLDER_LIMIT } from "@/features/catalogue/presentation";
import {
  readRecordsState,
  recordsFilterQuery,
  recordsRoute,
} from "@/features/catalogue/records-route";
import type {
  RecordCategoryPage,
  RecordCategorySummary,
  RecordSeries,
  SeriesRecord,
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
          "kind=lamp&scope=%2Fsoon&sort=x&tag=&tag=flush" +
            "&criterion=first&criterion=most&criterion=smallest",
        ),
      ),
    ).toEqual({
      measurements: {},
      edition: "Java",
      kind: "door",
      scope: "all_time",
      view: "series",
      criteria: ["smallest"],
      opening: "",
      doorType: null,
      sort: "catalogue",
      patterns: [],
      patternMatch: "any",
      unrestricted: false,
      restrictions: [],
      tags: ["flush"],
      creators: [],
      creatorMatch: "any",
    });
  });

  it("compares one criterion in series, smallest by default, and any criteria in the grid", () => {
    const state = (query: string) => readRecordsState("Java", new URLSearchParams(query));
    expect(state("").criteria).toEqual(["smallest"]);
    expect(state("criterion=first&criterion=fastest").criteria).toEqual(["fastest"]);
    expect(state("view=grid").criteria).toEqual([]);
    expect(state("view=grid&criterion=first&criterion=fastest").criteria).toEqual([
      "fastest",
      "first",
    ]);
  });

  it("lists every kind in the grid on the All tab, without door filters", () => {
    const state = readRecordsState(
      "Java",
      new URLSearchParams("kind=all&view=series&opening=3x3&door_type=Door"),
    );
    expect(state).toMatchObject({ kind: "all", view: "grid", criteria: [], opening: "" });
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
    const category: RecordCategorySummary = {
      build_kind: "door",
      edition: "Java",
      category_id: 3,
      catalogue_name: { formal: { first_line: "3×3 door", second_line: null }, inline: "3×3 door" },
      changed_at: record.changed_at ?? null,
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
      expect.stringMatching(/^\/records\/java\/\d+-/),
    );
  });

  it("stacks holders by their creators and counts those past the limit", () => {
    const [record] = recordFixtures();
    const holder = record?.holders[0];
    if (!record || !holder) throw new Error("The workbench needs a held record fixture.");
    const mention = { ...holder, author_name: holder.author_name ?? null };
    render(RecordCategoryTable, {
      categories: [
        {
          build_kind: "door",
          edition: "Java",
          category_id: 3,
          catalogue_name: {
            formal: { first_line: "3×3 door", second_line: null },
            inline: "3×3 door",
          },
          changed_at: record.changed_at ?? null,
          records: [
            {
              ...record,
              criterion: "fastest",
              metrics: record.metrics ?? {},
              holders: Array.from({ length: HOLDER_LIMIT + 2 }, (_, index) => ({
                ...mention,
                build_id: mention.build_id + index,
              })),
            },
          ],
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

  const listing = (items: RecordCategorySummary[]): RecordCategoryPage & { view: "grid" } => ({
    view: "grid",
    items,
    total: items.length,
    next: null,
    prev: null,
    criteria: [],
  });

  it("clears every filter from the empty state", () => {
    const url = new URL(`https://catalogue.invalid/records/java?${threeByThree}&tag=flush&page=2`);
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: listing([]),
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
      aliases: [{ key: "up_to_date", release: release(7, 7) }],
      releases: [release(7, 7), release(6, 6)],
    },
    { edition: "Bedrock" as const, aliases: [], releases: [release(9, 50)] },
  ];

  it("picks a version of either edition, keeping the filters from the first page", async () => {
    const url = new URL("https://catalogue.invalid/records/java?kind=extender&scope=6&page=2");
    render(RecordScopePicker, { url, edition: "Java", scope: "6", editions });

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
      "/records/java?kind=extender&scope=up_to_date",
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
    expect(link("1.21.50")).toHaveAttribute("href", "/records/bedrock?kind=extender&scope=9");
  });

  it("lists an edition's releases under their minor version, marking the current one", () => {
    const url = new URL("https://catalogue.invalid/records/java/releases?kind=extender&scope=6");
    render(RecordReleases, {
      url,
      releases: {
        edition: "Java",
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
      "/records/java?kind=extender&scope=3",
    );
    expect(screen.getByRole("link", { name: "1.21.4" })).toHaveAttribute(
      "href",
      "/records/java?kind=extender&scope=4",
    );
    expect(screen.getByRole("link", { name: m.recordsReleasesBack() })).toHaveAttribute(
      "href",
      "/records/java?kind=extender&scope=6",
    );
  });

  it("links a recent change to its record and shows the previous measurement", () => {
    render(RecentHolderChanges, {
      changes: [
        {
          record_id: 7,
          catalogue_name: {
            formal: { first_line: "Fastest 3×3 door", second_line: null },
            inline: "Fastest 3×3 door",
          },
          edition: "Java",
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
    });
    const recent = screen.getByRole("list", { name: m.recordsRecentChanges() });
    expect(within(recent).getByRole("link", { name: "Fastest 3×3 door" })).toHaveAttribute(
      "href",
      "/records/java/7-fastest-3-3-door",
    );
    expect(
      within(recent).getByText(m.recordsChangeValue({ value: "8 gt", previous: "10 gt" })),
    ).toBeVisible();
    expect(within(recent).getByText(m.recordsChangeReplacing())).toBeVisible();
  });

  it("keeps a typed opening in its field and links each suggestion with its builds", () => {
    const url = new URL(
      "https://catalogue.invalid/records/java?opening=4%2Bx4%2B&tag=flush&page=3",
    );
    const nav = recordsRoute("Java").at(url);
    render(OpeningFilter, {
      opening: readRecordsState("Java", url.searchParams).opening,
      choices: ["3x3", "nx(n+1)", "wide"],
      error: "Write limits such as n>=3.",
      form: nav.form(["opening"], { page: null }),
      href: (opening: string | null) => nav.update({ opening, page: null }),
    });

    expect(screen.getByRole("textbox", { name: m.doorOpeningLabel() })).toHaveValue("4+x4+");
    expect(screen.getByText("Write limits such as n>=3.")).toBeVisible();
    const picks = screen.getByRole("navigation", { name: m.doorOpeningSuggestions() });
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

  it("toggles criteria in the grid and lists only the chosen ones", () => {
    const [record] = recordFixtures();
    if (!record) throw new Error("The workbench needs a record fixture.");
    const url = new URL(
      "https://catalogue.invalid/records/java?view=grid&criterion=fastest&page=2",
    );
    const page = listing([
      {
        build_kind: "door",
        edition: "Java",
        category_id: 3,
        catalogue_name: {
          formal: { first_line: "3×3 door", second_line: null },
          inline: "3×3 door",
        },
        changed_at: record.changed_at ?? null,
        records: [{ ...record, criterion: "fastest", metrics: record.metrics ?? {}, holders: [] }],
      },
    ]);
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: { ...page, criteria: ["smallest", "fastest"] },
      pagination: {},
    });

    const toggle = screen.getByRole("button", {
      name: m.recordsCriteriaCurrent({ criteria: recordCriterionLabel("fastest") }),
    });
    const menu = document.getElementById(toggle.getAttribute("popovertarget") ?? "");
    const links = within(menu ?? document.body).getAllByRole("link", { hidden: true });
    expect(
      links.map((link) => [
        link.textContent.replaceAll(/\s+/g, " ").trim(),
        link.getAttribute("href"),
        link.getAttribute("aria-current"),
      ]),
    ).toEqual([
      [m.recordsCriteriaAll(), "/records/java?view=grid", null],
      [
        recordCriterionLabel("smallest"),
        "/records/java?view=grid&criterion=smallest&criterion=fastest",
        null,
      ],
      [recordCriterionLabel("fastest"), "/records/java?view=grid", "true"],
    ]);
    const headers = screen.getAllByRole("columnheader").map((header) => header.textContent.trim());
    expect(headers.slice(1)).toEqual([recordCriterionLabel("fastest")]);
  });

  it("offers no series view on the All tab", () => {
    const [record] = recordFixtures();
    if (!record) throw new Error("The workbench needs a record fixture.");
    const url = new URL("https://catalogue.invalid/records/java?kind=all");
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: {
        ...listing([
          {
            build_kind: "extender",
            edition: "Java",
            category_id: 4,
            catalogue_name: {
              formal: { first_line: "Extender", second_line: null },
              inline: "Extender",
            },
            changed_at: null,
            records: [
              { ...record, criterion: "fastest", metrics: record.metrics ?? {}, holders: [] },
            ],
          },
        ]),
        criteria: ["first", "fastest"],
      },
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
    expect(screen.queryByRole("navigation", { name: m.recordsView() })).toBeNull();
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
      pagination: {},
    });

    expect(screen.queryByRole("link", { name: m.recordsClearFilters() })).toBeNull();
  });
  const series = (records: SeriesRecord[]): RecordSeries => ({
    build_kind: "door",
    edition: "Java",
    series_id: 3,
    catalogue_name: {
      formal: { first_line: "Seamless door", second_line: "Observerless" },
      inline: "Seamless door (Observerless)",
    },
    changed_at: "2026-09-01T00:00:00Z",
    records,
  });
  const sized = (record_id: number, width: number, holders: SeriesRecord["holders"]) => ({
    record_id,
    catalogue_name: {
      formal: {
        first_line: `Smallest ${String(width)}×${String(width)} seamless door`,
        second_line: null,
      },
      inline: `Smallest ${String(width)}×${String(width)} seamless door`,
    },
    criterion: "smallest" as const,
    metrics: { volume: { value: width * 40, unit: "blocks" as const, display: "" } },
    holders,
    holder_since: null,
    door_opening: { width, height: width, depth: 1 },
    length: null,
  });

  it("lists a series under its pattern with a card per size and holder", () => {
    const [record] = recordFixtures();
    const holder = record?.holders[0];
    if (!holder) throw new Error("The workbench needs a held record fixture.");
    const mention = { ...holder, author_name: holder.author_name ?? null };
    render(RecordSeriesList, {
      series: [series([sized(1, 2, [mention, { ...mention, build_id: 99 }]), sized(2, 3, [])])],
    });

    const section = screen.getByRole("region", { name: "Seamless door" });
    const [first, second, three] = within(section).getAllByRole("listitem");
    if (!first || !second || !three) throw new Error("The series needs a card per holder.");
    // A shared holder's card, preview included, leads to the record, which leads on to the
    // build.
    for (const card of [first, second]) {
      expect(within(card).getByRole("link", { name: "2×2" })).toHaveAttribute(
        "href",
        "/records/java/1-smallest-2-2-seamless-door",
      );
      expect(
        within(card)
          .getAllByRole("link")
          .filter((link) => link.getAttribute("href")?.startsWith("/builds/")),
      ).toEqual([]);
    }
    // The run is labelled once, at its start.
    expect(within(first).getByText(m.recordsSeriesShared())).toBeVisible();
    expect(within(second).queryByText(m.recordsSeriesShared())).toBeNull();
    expect(within(three).getByText(m.recordNoneYet())).toBeVisible();
  });

  it("prioritizes only the first series card's thumbnail", () => {
    const holder = recordFixtures()[0]?.holders[0];
    if (!holder) throw new Error("The workbench needs a held record fixture.");
    const mention = { ...holder, author_name: holder.author_name ?? null };
    render(RecordSeriesList, {
      series: [
        series([sized(1, 2, [mention, { ...mention, build_id: 99 }]), sized(2, 3, [mention])]),
        { ...series([sized(3, 5, [mention])]), series_id: 4 },
      ],
    });

    const images = screen.getAllByRole("img");
    const [first, ...later] = images;
    expect(images).toHaveLength(4);
    expect(first).toHaveAttribute("loading", "eager");
    expect(first).toHaveAttribute("fetchpriority", "high");
    for (const image of later) {
      expect(image).toHaveAttribute("loading", "lazy");
      expect(image).not.toHaveAttribute("fetchpriority");
    }
  });

  it("lists every frontier point of a size, each linking to its build", () => {
    const [record] = recordFixtures();
    const holder = record?.holders[0];
    if (!holder) throw new Error("The workbench needs a held record fixture.");
    const mention = { ...holder, author_name: holder.author_name ?? null };
    const frontier = {
      ...sized(1, 2, [mention]),
      criterion: "frontier" as const,
      metrics: {},
      frontier: [
        { volume: 80, timings: [20, 10], holders: [mention] },
        { volume: 120, timings: [20, 6], holders: [{ ...mention, build_id: 99 }] },
      ],
    };
    render(RecordSeriesList, { series: [series([frontier])] });

    const section = screen.getByRole("region", { name: "Seamless door" });
    expect(within(section).getByRole("link", { name: "2×2" })).toHaveAttribute(
      "href",
      "/records/java/1-smallest-2-2-seamless-door",
    );
    const points = within(section).getAllByRole("heading", { level: 4 });
    expect(points.map((point) => within(point).getByRole("link").getAttribute("href"))).toEqual([
      `/builds/${String(mention.build_id)}`,
      "/builds/99",
    ]);
    expect(within(section).getByText(/4 gt faster/)).toBeVisible();
  });

  it("offers one criterion at a time in series and switches view keeping it", () => {
    const url = new URL("https://catalogue.invalid/records/java?criterion=fastest&page=2");
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: {
        view: "series",
        items: [series([])],
        total: 1,
        next: null,
        prev: null,
        criteria: ["smallest", "fastest"],
      },
      pagination: {},
    });

    expect(screen.getByText(m.recordsSeriesTotal({ count: 1 }))).toBeVisible();
    const toggle = screen.getByRole("button", {
      name: m.recordsCriterionCurrent({ criterion: recordCriterionLabel("fastest") }),
    });
    const menu = document.getElementById(toggle.getAttribute("popovertarget") ?? "");
    const links = within(menu ?? document.body).getAllByRole("link", { hidden: true });
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/records/java",
      "/records/java?criterion=fastest",
    ]);
    const views = screen.getByRole("navigation", { name: m.recordsView() });
    expect(within(views).getByRole("link", { name: m.recordsViewGrid() })).toHaveAttribute(
      "href",
      "/records/java?criterion=fastest&view=grid",
    );
  });
});
