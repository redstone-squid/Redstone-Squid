import { render, screen, within } from "@testing-library/svelte";
import { describe, expect, it } from "vitest";
import DoorSizeFilter from "@/features/catalogue/DoorSizeFilter.svelte";
import RecordCategoryTable from "@/features/catalogue/RecordCategoryTable.svelte";
import RecordSeriesList from "@/features/catalogue/RecordSeriesList.svelte";
import RecentHolderChanges from "@/features/catalogue/RecentHolderChanges.svelte";
import RecordsPage from "@/features/catalogue/RecordsPage.svelte";
import {
  ANY_DOOR_SIZE,
  commonDoorSizes,
  doorOpenings,
  doorSizeLabel,
  doorSizeQuery,
  readDoorSize,
} from "@/features/catalogue/door-size";
import { HOLDER_LIMIT } from "@/features/catalogue/presentation";
import { readRecordsState } from "@/features/catalogue/records-route";
import type {
  RecordCategoryPage,
  RecordCategorySummary,
  RecordSeries,
  SeriesRecord,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import {
  openingShapeLabel,
  recordCriterionLabel,
  versionScopeLabel,
} from "@/locales/vocabulary.gen";
import { recordFixtures } from "@/workbench/fixtures";

const threeByThree = "min_width=3&max_width=3&min_height=3&max_height=3";

describe("records page", () => {
  it("falls back to all-time doors of any size for missing or unknown query values", () => {
    expect(
      readRecordsState(
        "Java",
        new URLSearchParams(
          "kind=lamp&scope=%2Fsoon&sort=x&min_width=0&max_height=3.5&shape=round&tag=&tag=flush" +
            "&criterion=first&criterion=most&criterion=smallest",
        ),
      ),
    ).toEqual({
      edition: "Java",
      kind: "door",
      scope: "all_time",
      view: "series",
      criteria: ["smallest"],
      size: ANY_DOOR_SIZE,
      doorType: null,
      sort: "catalogue",
      patterns: [],
      patternMatch: "any",
      unrestricted: false,
      restrictions: [],
      tags: ["flush"],
      creator: null,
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

  it("ignores a door size outside the door tab and swaps an inverted range", () => {
    expect(readRecordsState("Java", new URLSearchParams("kind=extender&min_width=3")).size).toEqual(
      ANY_DOOR_SIZE,
    );
    expect(
      readRecordsState("Java", new URLSearchParams("min_depth=4&max_depth=2&shape=tall")).size,
    ).toEqual({
      ...ANY_DOOR_SIZE,
      min_depth: 2,
      max_depth: 4,
      shape: "tall",
    });
  });

  it("names sizes the way catalogue names and ranges read", () => {
    const size = readDoorSize(
      new URLSearchParams("min_width=3&max_width=3&min_height=3&max_height=3"),
    );
    expect(doorSizeLabel(size)).toBe("3×3");
    expect(doorSizeLabel({ ...size, min_depth: 2, max_depth: 2 })).toBe("3×3×2");
    expect(doorSizeLabel({ ...ANY_DOOR_SIZE, min_width: 4, max_width: 8, shape: "square" })).toBe(
      m.doorSizeWithShape({
        size: m.doorSizeArea({ width: "4–8", height: m.doorSizeAnyAxis() }),
        shape: openingShapeLabel("square"),
      }),
    );
    expect(doorSizeLabel({ ...ANY_DOOR_SIZE, shape: "wide" })).toBe(openingShapeLabel("wide"));
    expect(doorSizeLabel(ANY_DOOR_SIZE)).toBe(m.doorSizeAny());
    expect(doorSizeLabel({ ...ANY_DOOR_SIZE, min_depth: 2 })).toBe(
      m.doorSizeDepthOnly({ depth: "2+" }),
    );
    expect(doorSizeLabel({ ...ANY_DOOR_SIZE, max_height: 4, min_depth: 2, max_depth: 2 })).toBe(
      m.doorSizeVolume({ width: m.doorSizeAnyAxis(), height: "≤4", depth: "2" }),
    );
  });

  it("asks the API for the size's bounds and leaves open ones out", () => {
    expect(doorSizeQuery({ ...ANY_DOOR_SIZE, min_width: 4, max_depth: 1, shape: "tall" })).toEqual({
      door_width_min: 4,
      door_width_max: undefined,
      door_height_min: undefined,
      door_height_max: undefined,
      door_depth_min: undefined,
      door_depth_max: 1,
      door_shape: "tall",
    });
  });

  it("counts each opening once whatever its depth, and picks the most common", () => {
    const openings = doorOpenings([
      { width: 2, height: 2, depth: 1, records: 9, builds: 5 },
      { width: 3, height: 3, depth: 1, records: 14, builds: 9 },
      { width: 3, height: 3, depth: 3, records: 2, builds: 2 },
      { width: 30, height: 5, depth: 1, records: 1, builds: 1 },
    ]);
    expect(openings).toEqual([
      { width: 2, height: 2, builds: 5 },
      { width: 3, height: 3, builds: 11 },
      { width: 30, height: 5, builds: 1 },
    ]);
    expect(commonDoorSizes(openings, 2).map(doorSizeLabel)).toEqual(["2×2", "3×3"]);
  });

  it("puts each record under its criterion and leaves missing criteria empty", () => {
    const [record] = recordFixtures();
    if (!record) throw new Error("The workbench needs a record fixture.");
    const category: RecordCategorySummary = {
      build_kind: "door",
      edition: "Java",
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
          category_key: "door:door|3x3|t[]|Door:r[]:p[]",
          catalogue_name: {
            formal: { first_line: "3×3 door", second_line: null },
            inline: "3×3 door",
          },
          changed_at: record.computed_at,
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
    choices: {
      matching: { records: 3, builds: 2 },
      kinds: { door: { records: 3, builds: 2 } },
      criteria: {},
      door_sizes: [
        { width: 3, height: 3, depth: 1, records: 2, builds: 1 },
        { width: 30, height: 5, depth: 1, records: 1, builds: 1 },
      ],
      door_orientations: { Door: { records: 3, builds: 2 } },
      tags: [
        {
          slug: "flush",
          name: "Flush",
          records: 2,
          builds: 1,
          role: "restriction",
          restriction_type: "wiring-placement",
        },
      ],
      creators: [],
    },
  });

  it("keeps the chosen filters in every link and starts again from the first page", () => {
    const url = new URL(`https://catalogue.invalid/records/java?${threeByThree}&tag=flush&page=2`);
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: listing([]),
      versionOptions: [{ key: "up_to_date", version_id: 7, release: "Java 1.21.7" }],
      pagination: {},
    });

    // The versions menu's popover is closed, which hides its links from role queries.
    expect(
      screen.getByRole("link", {
        name: new RegExp(`^${versionScopeLabel("up_to_date")}`),
        hidden: true,
      }),
    ).toHaveAttribute("href", `/records/java?${threeByThree}&tag=flush&scope=up_to_date`);
    expect(screen.getByText(m.recordsNoMatch())).toBeVisible();
    expect(screen.getByRole("link", { name: m.recordsClearFilters() })).toHaveAttribute(
      "href",
      "/records/java",
    );
  });

  it("switches edition with the filters kept and the other edition's release dropped", () => {
    const url = new URL("https://catalogue.invalid/records/java?kind=extender&scope=7&page=2");
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: listing([]),
      pagination: {},
    });

    const editions = screen.getByRole("navigation", { name: m.recordsEdition() });
    expect(within(editions).getByRole("link", { name: m.recordsEditionBedrock() })).toHaveAttribute(
      "href",
      "/records/bedrock?kind=extender",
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

  it("keeps a size outside the common picks in the panel's fields", () => {
    const url = new URL(
      "https://catalogue.invalid/records/java?min_width=4&shape=square&tag=flush&page=3",
    );
    render(DoorSizeFilter, {
      url,
      size: readRecordsState("Java", url.searchParams).size,
      counts: listing([]).choices.door_sizes,
    });

    const picks = screen.getByRole("navigation", { name: m.doorSizeCommon() });
    expect(within(picks).getByRole("link", { name: "3×3" })).toHaveAttribute(
      "href",
      "/records/java?min_width=3&tag=flush&max_width=3&min_height=3&max_height=3",
    );
    const panel = screen.getByRole("form", { name: m.doorSizeAll() });
    expect(panel).toBeVisible();
    expect(panel).toHaveFormValues({
      min_width: "4",
      max_width: "",
      shape: "square",
      tag: "flush",
    });
    // Widths past 20 share the grid's last column.
    const wide = m.doorSizeCell({ width: m.doorSizeAtLeast({ min: 21 }), height: "5", count: 1 });
    expect(within(panel).getByRole("link", { name: wide })).toHaveAttribute(
      "href",
      "/records/java?min_width=21&tag=flush&min_height=5&max_height=5",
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
        category_key: "door:door|3x3|t[]|Door:r[]:p[]",
        catalogue_name: {
          formal: { first_line: "3×3 door", second_line: null },
          inline: "3×3 door",
        },
        changed_at: record.computed_at,
        records: [{ ...record, criterion: "fastest", metrics: record.metrics ?? {}, holders: [] }],
      },
    ]);
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: {
        ...page,
        choices: {
          ...page.choices,
          criteria: { smallest: { records: 3, builds: 3 }, fastest: { records: 2, builds: 2 } },
        },
      },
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
        `${recordCriterionLabel("smallest")} ${m.recordsBuildCount({ count: 3 })}`,
        "/records/java?view=grid&criterion=smallest&criterion=fastest",
        null,
      ],
      [
        `${recordCriterionLabel("fastest")} ${m.recordsBuildCount({ count: 2 })}`,
        "/records/java?view=grid",
        "true",
      ],
    ]);
    const headers = screen.getAllByRole("columnheader").map((header) => header.textContent.trim());
    expect(headers.slice(1)).toEqual([recordCriterionLabel("fastest")]);
  });

  it("offers no clearing outside the filtered door tab", () => {
    const url = new URL("https://catalogue.invalid/records/java?kind=utility");
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: {
        ...listing([]),
        choices: {
          matching: { records: 0, builds: 0 },
          kinds: {},
          criteria: {},
          door_sizes: [],
          door_orientations: {},
          tags: [],
          creators: [],
        },
      },
      pagination: {},
    });

    expect(screen.queryByRole("link", { name: m.recordsClearFilters() })).toBeNull();
  });
  const series = (records: SeriesRecord[]): RecordSeries => ({
    build_kind: "door",
    edition: "Java",
    series_key: "door:door|t[]|Door:r[]:p[]",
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
    // Each shared holder's card links to the record and previews its own build.
    for (const [card, buildId] of [
      [first, mention.build_id],
      [second, 99],
    ] as const) {
      expect(within(card).getByRole("link", { name: "2×2" })).toHaveAttribute(
        "href",
        "/records/java/1-smallest-2-2-seamless-door",
      );
      expect(
        within(card)
          .getAllByRole("link")
          .map((link) => link.getAttribute("href"))
          .filter((href) => href?.startsWith("/builds/")),
      ).toEqual([`/builds/${String(buildId)}`]);
    }
    expect(within(first).getByText(m.recordSharedCount({ count: 2 }))).toBeVisible();
    expect(within(second).getByText(m.recordsSeriesShared())).toBeVisible();
    expect(within(three).getByText(m.recordNoneYet())).toBeVisible();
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
    const choices = {
      ...listing([]).choices,
      criteria: { smallest: { records: 3, builds: 3 }, fastest: { records: 2, builds: 2 } },
    };
    render(RecordsPage, {
      url,
      state: readRecordsState("Java", url.searchParams),
      listing: { view: "series", items: [series([])], total: 1, next: null, prev: null, choices },
      pagination: {},
    });

    expect(screen.getByText(m.recordsMatching(choices.matching))).toBeVisible();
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
