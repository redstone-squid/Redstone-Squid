import { recordCriterionLabel } from "@/locales/vocabulary.gen";
import { omit, pick } from "es-toolkit";
import * as m from "@/locales/messages-workbench.gen";
import type {
  ExpandableSummary,
  OpeningCheck,
  MeasuredBuilds,
  BuildDetail,
  MultiSizeHolding,
  Holding,
  CollectionSummary,
  CompatibilityRun,
  CreatorStats,
  PublicBuildCredit,
  PublicBuildMention,
  PublicBuildSummary,
  RecordView,
  PublicRecordSummary,
  RecordCriterion,
  RecordHolderPeriod,
  RecordHolderSummary,
  RestrictionGroup,
  RecordMetric,
  MinecraftVersion,
  ReleaseRange,
  VersionResults,
  MultiSizeRecordRef,
  OpeningRecord,
  CategorySearch,
  SizeRecord,
  RecordEditionReleases,
  RecordHolderChange,
  SearchResultPage,
} from "@/generated/types.gen";
import type { DoorSizeRow } from "@/features/catalogue/records/DoorSizeTable.svelte";

const EXPANDABLE_SCALING = {
  kind: "expandable",
  width: { formula: "w", minimum: 2, maximum: null, unbounded: true, step: 1 },
  height: { formula: "3", minimum: 3, maximum: 3, unbounded: false, step: null },
  depth: null,
  variants: 1,
  volume: "40+20w",
} satisfies ExpandableSummary;

/** What an expandable door's page answers for an opening it reaches, and for one it can't be built at. */
export const DOOR_CHECKS = {
  supported: {
    opening: [5, 3, 1],
    at: { opening: [5, 3, 1], supported: true, volume: 140, opening_time: 12, closing_time: 15 },
  },
  unsupported: {
    opening: [5, 4, 1],
    at: null,
    nearest: [
      [5, 3, 1],
      [6, 3, 1],
    ],
  },
} satisfies Record<string, OpeningCheck>;

const creators = (...names: string[]) => names.map((name) => ({ name, account_id: null }));

const fixtureName = (first_line: string, second_line: string | null = null) => ({
  formal: { first_line, second_line },
  inline: second_line === null ? first_line : `${first_line} (${second_line})`,
});

function build(
  id: number,
  title: string,
  overrides: Partial<PublicBuildSummary> = {},
): PublicBuildSummary {
  return {
    id,
    revision: 1,
    catalogue_name: fixtureName(title),
    given_name: null,
    status: "approved",
    category: "door",
    dimensions: { width: 9, height: 7, depth: 4 },
    creators: [],
    tags: [],
    preview: null,
    version_spec: { java: {} },
    versions: [],
    version_ranges: [],
    opening_time: 8,
    closing_time: null,
    created_at: "2026-01-12T00:00:00Z",
    updated_at: null,
    ...overrides,
  };
}

const image = (url: string) => ({ kind: "image" as const, url });

/** Builds for the production cards. Illustrations, not real schematics. */
export function buildFixtures(): PublicBuildSummary[] {
  return [
    build(1, m.storyCopperBolt55(), {
      creators: creators("CircuitSage", "红石猫"),
      preview: image("/fixtures/copper-door.svg"),
    }),
    build(2, m.storyObserverlessIris(), {
      creators: creators("Space Builder"),
      dimensions: { width: 12, height: 12, depth: 5 },
      opening_time: 12,
      preview: image("/fixtures/iris-door.svg"),
    }),
    build(3, m.storySlimExtender(), {
      category: "extender",
      creators: creators("CircuitSage"),
      dimensions: { width: 3, height: 5, depth: 8 },
      opening_time: null,
    }),
  ];
}

/** The first build belongs to one shared collection and can be added to a private one. */
export function collectionFixtures(): CollectionSummary[] {
  const fields = {
    revision: 1,
    description: null,
    owner: null,
    updated_at: "2026-03-08T12:00:00Z",
  };
  return [
    {
      ...fields,
      id: "00000000-0000-4000-8000-000000000001",
      title: m.storyRecordsHeld(),
      visibility: "unlisted",
      entry_count: 3,
      entry_id: "00000000-0000-4000-8000-000000000011",
      thumbnails: [
        image("/fixtures/copper-door.svg"),
        image("/fixtures/iris-door.svg"),
        image("/fixtures/slim-extender.svg"),
      ],
    },
    {
      ...fields,
      id: "00000000-0000-4000-8000-000000000002",
      title: m.storyDoorBuilds(),
      visibility: "private",
      entry_count: 1,
      entry_id: null,
      thumbnails: [image("/fixtures/iris-door.svg")],
    },
  ];
}

/** One build per way the card and its parts can look. */
export function buildScenarios() {
  const [standard, long, noPreview] = buildFixtures() as [
    PublicBuildSummary,
    PublicBuildSummary,
    PublicBuildSummary,
  ];
  return {
    standard,
    noPreview,
    unavailableImage: {
      ...standard,
      id: 4,
      preview: image("https://media.fixture.invalid/broken.png"),
    },
    unknownMeasurements: build(5, m.storySlimExtender(), {
      category: "extender",
      creators: creators("CircuitSage"),
      dimensions: { width: null, height: 5, depth: null },
      opening_time: null,
      preview: image("/fixtures/slim-extender.svg"),
    }),
    complexOpening: {
      ...long,
      id: 7,
      given_name: null,
      catalogue_name: {
        ...fixtureName("Flush Expandable Door"),
        opening: {
          term: "Expandable",
          configurations: [
            { formula: "(2n+1) × (n*n+3)", label: null, condition: "n mod 2 = 1" },
            { formula: "2n × (n*n+4)", label: null, condition: "n mod 2 = 0" },
          ],
        },
      },
      scaling: {
        kind: "expandable" as const,
        width: null,
        height: null,
        depth: null,
        variants: 2,
        volume: null,
      },
    },
    expandable: {
      ...standard,
      id: 8,
      given_name: null,
      catalogue_name: fixtureName("3 high Expandable Piston Door"),
      scaling: EXPANDABLE_SCALING,
    },
    listedAtOpening: {
      ...standard,
      id: 9,
      given_name: null,
      catalogue_name: fixtureName("3 high Expandable Piston Door"),
      scaling: { ...EXPANDABLE_SCALING, at: DOOR_CHECKS.supported.at },
    },
    tileable: {
      ...standard,
      id: 10,
      given_name: null,
      catalogue_name: fixtureName("3 high Tileable Piston Door"),
      scaling: {
        kind: "tileable" as const,
        width: 1,
        height: 3,
        volume: 24,
        volume_approximate: false,
      },
    },
    crowded: {
      ...long,
      id: 6,
      creators: creators(
        "Space Builder",
        "CircuitSage",
        "红石猫",
        "PistonPioneer",
        "FlushFanatic",
        "TorchTinkerer",
      ),
    },
  };
}

// A holder summary that also serves as a mention, as release runs name their holders.
const holderOf = (build: PublicBuildSummary): RecordHolderSummary & PublicBuildMention => ({
  build_id: build.id,
  catalogue_name: build.catalogue_name,
  given_name: build.given_name,
  creators: build.creators,
  preview: build.preview,
});

const ticksMetric = (ticks: number): RecordMetric => ({
  value: ticks,
  unit: "game_ticks",
  display: m.buildTicks({ ticks }),
});
const blocksMetric = (count: number): RecordMetric => ({
  value: count,
  unit: "blocks",
  display: m.buildBlocks({ count }),
});

function record(
  id: number,
  title: string,
  overrides: Partial<PublicRecordSummary> = {},
): PublicRecordSummary {
  const holderIds = overrides.holder_build_ids ?? [1];
  const builds = buildFixtures();
  return {
    record_id: id,
    catalogue_name: fixtureName(title),
    criterion: "fastest",
    build_kind: "door",
    edition: "Java",
    category_id: id,
    category_name: fixtureName(title),
    series_id: id,
    series_name: fixtureName(title),
    release: null,
    status: "resolved",
    holder_build_ids: holderIds,
    holders: holderIds.flatMap((buildId) => {
      const holder = builds.find((candidate) => candidate.id === buildId);
      return holder ? [holderOf(holder)] : [];
    }),
    metrics: { opening_time: ticksMetric(8) },
    holder_since: "2026-01-12T00:00:00Z",
    changed_at: "2026-01-12T00:00:00Z",
    ...overrides,
  };
}

export function recordFixtures(): PublicRecordSummary[] {
  return [
    record(1, m.storyFastestFlushDoor(), {
      record_id: 901,
      catalogue_name: fixtureName(m.storyFastestFlushDoor(), m.storyFullFlushSeamless()),
    }),
    record(2, m.storySmallestIris(), {
      record_id: 902,
      criterion: "smallest",
      release: { version_id: 7, major: 1, minor: 21, patch: 7 },
      status: "unresolved",
      holder_build_ids: [1, 2],
      tied_build_ids: [3],
      refresh_pending: true,
      metrics: { volume: blocksMetric(180) },
    }),
  ];
}

/** A page of records for the table: different criteria, kinds, holders, and no holder. */
export function recordTableFixtures(): PublicRecordSummary[] {
  return [
    ...recordFixtures(),
    record(3, m.storySmallestExtender(), {
      record_id: 903,
      criterion: "smallest",
      build_kind: "extender",
      holder_build_ids: [3],
      metrics: { volume: blocksMetric(45) },
      holder_since: "2025-06-10T00:00:00Z",
    }),
    record(4, m.storyFirstIris(), {
      record_id: 904,
      criterion: "first",
      build_kind: "entrance",
      holder_build_ids: [],
      metrics: {},
      holder_since: null,
    }),
  ];
}

/**
 * Records for the series table: one criterion's records, each series' together. A door pattern
 * at three sizes, one shared and one with no holder, beside a series with only the middle size.
 */
export function recordSeriesFixtures(): PublicRecordSummary[] {
  const sized = (id: number, series: number, name: string, width: number, holders: number[]) =>
    record(id, m.storySmallestIris(), {
      criterion: "smallest",
      category_id: id,
      series_id: series,
      series_name: fixtureName(name),
      door_opening: { width, height: width, depth: 1 },
      holder_build_ids: holders,
      metrics: { volume: blocksMetric(width * 40) },
    });
  const seamless = fixtureName(m.storyObserverlessIris(), m.storyFullFlushSeamless()).inline;
  return [
    sized(911, 911, seamless, 2, [1]),
    sized(912, 911, seamless, 3, [2, 1, 3]),
    sized(913, 911, seamless, 4, []),
    sized(921, 921, m.storyIrisDoor(), 3, [2]),
  ];
}

/** The first series' records over many sizes. */
export function multiSizeFixtures(): Record<string, MultiSizeRecordRef[]> {
  const catalogue_name = fixtureName(m.storyIrisDoor());
  return {
    911: [
      { record_id: 5, catalogue_name, edition: "Java", span: { shape: "height", size: 3 } },
      { record_id: 6, catalogue_name, edition: "Java", span: { shape: "square" } },
    ],
  };
}

/** Frontier records for the series table: a pattern at two sizes, smallest first. */
export function frontierSeriesFixtures(): PublicRecordSummary[] {
  const frontier = (id: number, width: number, points: [number, number[], number[]][]) =>
    record(id, m.storyObserverlessIris(), {
      criterion: "frontier",
      series_id: 931,
      series_name: fixtureName(m.storyObserverlessIris()),
      door_opening: { width, height: width, depth: 1 },
      holder_build_ids: [...new Set(points.flatMap(([, , holders]) => holders))],
      metrics: {},
      frontier: {
        points: points.map(([volume, timings, holder_ids]) => ({
          volume,
          timings,
          holder_ids,
          tied_ids: [],
        })),
      },
    });
  return [
    frontier(931, 2, [
      [96, [40, 30], [1]],
      [140, [24, 30], [2]],
      [160, [24, 20], [3]],
      [300, [8, 12], [2, 1]],
    ]),
    frontier(932, 3, [
      [180, [60, 40], [2]],
      [420, [16, 16], [1]],
    ]),
  ];
}

/** Record cards for each state the card calls out. */
export function recordScenarios() {
  const title = m.storyFastestFlushDoor();
  return {
    single: record(10, title, { catalogue_name: fixtureName(title, m.storyFullFlushSeamless()) }),
    noSubtitle: record(11, title),
    noHolder: record(17, title, { holder_build_ids: [], metrics: {} }),
    shared: record(12, title, { holder_build_ids: [1, 2] }),
    tied: record(13, title, { tied_build_ids: [3] }),
    currentVersion: record(14, title, {
      release: { version_id: 7, major: 1, minor: 21, patch: 7 },
    }),
    refreshPending: record(15, title, { refresh_pending: true }),
    everything: record(16, title, {
      catalogue_name: fixtureName(title, m.storyFullFlushSeamless()),
      holder_build_ids: [1, 2],
      tied_build_ids: [3],
      release: { version_id: 7, major: 1, minor: 21, patch: 7 },
      refresh_pending: true,
    }),
  };
}

const criteria: RecordCriterion[] = [
  "first",
  "fastest",
  "smallest",
  "fastest_smallest",
  "smallest_fastest",
  "frontier",
];
export const recordPerCriterion = () =>
  criteria.map((criterion, index) =>
    record(20 + index, `${recordCriterionLabel(criterion)} ${m.storyFlushPistonDoor()}`, {
      criterion,
      metrics: {
        opening_time: ticksMetric(8),
        volume: blocksMetric(64),
        completion_at: {
          value: "2026-01-12",
          unit: "date",
          display: "2026-01-12",
        },
      },
    }),
  );

export function recordDetail(
  summary: PublicRecordSummary,
  holders: PublicBuildSummary[],
  overrides: Partial<RecordView> = {},
): RecordView {
  return {
    ...pick(summary, [
      "record_id",
      "catalogue_name",
      "build_kind",
      "criterion",
      "category_id",
      "edition",
      "metrics",
      "frontier",
      "holder_since",
      "refresh_pending",
    ]),
    release: null,
    holder_builds: holders,
    changed_at: "2026-02-03T00:00:00Z",
    ...overrides,
  };
}

/** Three periods: one holder, two sharing, then the current one. */
export function recordHistory(): RecordHolderPeriod[] {
  const [copper, iris, slim] = buildFixtures() as [
    PublicBuildSummary,
    PublicBuildSummary,
    PublicBuildSummary,
  ];
  return [
    {
      build_ids: [3],
      held_from: "2025-03-01T00:00:00Z",
      held_until: "2025-09-14T00:00:00Z",
      holders: [holderOf(slim)],
      metrics: { opening_time: ticksMetric(14) },
    },
    {
      build_ids: [1, 2],
      held_from: "2025-09-14T00:00:00Z",
      held_until: "2026-01-12T00:00:00Z",
      holders: [holderOf(copper), holderOf(iris)],
      metrics: { opening_time: ticksMetric(12) },
    },
    {
      build_ids: [1],
      held_from: "2026-01-12T00:00:00Z",
      held_until: null,
      holders: [holderOf(copper)],
      metrics: { opening_time: ticksMetric(8) },
    },
  ];
}

/** A record that five builds held in turn, the first with no known number. */
export const longHistory = (): RecordHolderPeriod[] =>
  ([null, 40, 31, 22, 12] as const).map((ticks, index, all): RecordHolderPeriod => {
    const start = (year: number) => `${String(year)}-04-10T00:00:00Z`;
    const [period] = recordHistory();
    return {
      ...(period ?? { build_ids: [] }),
      held_from: start(2021 + index),
      held_until: index === all.length - 1 ? null : start(2022 + index),
      ...(ticks === null ? { metrics: {} } : { metrics: { opening_time: ticksMetric(ticks) } }),
    };
  });

/** Holder history whose periods name only build numbers, as older records do. */
export const unnamedHistory = (): RecordHolderPeriod[] =>
  recordHistory().map((period) => omit(period, ["holders", "metrics"]));

/** Builds behind the frontier scenario's points, three of them too big or slow for its chart. */
export const frontierCompetitors = (): MeasuredBuilds => ({
  builds: Array.from({ length: 48 }, (_, index) => ({
    id: 200 + index,
    name: m.storyCopperBolt(),
    volume: Math.round(150 * 1.045 ** index) + ((index * 37) % 90),
    time: 23 + ((index * 13) % 30),
  })),
  unmeasured: 31,
});

/** A flying machine frontier. Its timings are game ticks per block, from 2 to 5 blocks per second. */
export const flightFrontier = (): {
  record: Pick<RecordView, "record_id" | "build_kind" | "frontier">;
  competitors: MeasuredBuilds;
} => ({
  record: {
    record_id: 37,
    build_kind: "flying_machine",
    frontier: {
      points: [
        [8, 10],
        [14, 20 / 3],
        [24, 5],
        [60, 4],
      ].map(([volume = null, pace = null], index) => ({
        volume,
        timings: [pace],
        holder_ids: [index + 1],
        tied_ids: [],
      })),
    },
  },
  competitors: {
    builds: [
      { id: 21, name: m.storyFastestFlushDoor(), volume: 20, time: 10 },
      { id: 22, name: m.storyFastestFlushDoor(), volume: 40, time: 20 },
    ],
    unmeasured: 0,
  },
});

/** Named holders of the frontier scenario's points, all but build 101. */
const frontierHolders = () => {
  const [copper, iris, slim] = buildFixtures() as [
    PublicBuildSummary,
    PublicBuildSummary,
    PublicBuildSummary,
  ];
  return [102, 103, 104, 105, 106, 107, 108, 109, 111].map((id, index) => ({
    ...([copper, iris, slim][index % 3] ?? copper),
    id,
    given_name: `Mk ${index + 1}`,
  }));
};

/** Both boundary points, steps that only improve a later timing, and a holder that is hidden. */
export const frontierRecord = (): RecordView =>
  recordDetail(
    record(36, m.storyFastestFlushDoor(), { criterion: "frontier" }),
    frontierHolders(),
    {
      tied_builds: [{ ...buildScenarios().noPreview, id: 110 }],
      frontier: {
        points: [
          { volume: 96, timings: [null, null, null, null], holder_ids: [101], tied_ids: [] },
          { volume: 120, timings: [22, 20, 30, 28], holder_ids: [102], tied_ids: [] },
          { volume: 150, timings: [22, 20, 26, 24], holder_ids: [103], tied_ids: [] },
          { volume: 180, timings: [16, 14, 24, 22], holder_ids: [104, 105], tied_ids: [] },
          { volume: 240, timings: [16, 14, 20, 20], holder_ids: [106], tied_ids: [] },
          { volume: 252, timings: [16, 12, 20, 20], holder_ids: [107], tied_ids: [] },
          { volume: 320, timings: [11, 10, 18, 18], holder_ids: [108], tied_ids: [110] },
          { volume: 410, timings: [8, 8, 16, 16], holder_ids: [109], tied_ids: [] },
          { volume: null, timings: [6, 6, 14, 14], holder_ids: [111], tied_ids: [] },
        ],
      },
    },
  );

/** One change of each kind: a record beaten twice over, tied, and taken by the next best build. */
export function holderChanges(): RecordHolderChange[] {
  const [copper, iris, slim] = buildFixtures().map(holderOf);
  if (!copper || !iris || !slim) throw new Error("The workbench needs three build fixtures.");
  const change = (
    record_id: number,
    title: string,
    overrides: Partial<RecordHolderChange>,
  ): RecordHolderChange => ({
    record_id,
    catalogue_name: fixtureName(title),
    criterion: "fastest",
    build_kind: "door",
    edition: "Java",
    published_at: "2026-01-12T00:00:00Z",
    holder_build_ids: [copper.build_id],
    previous_holder_build_ids: [iris.build_id],
    holders: [copper],
    previous_holders: [iris],
    metrics: { opening_time: ticksMetric(8) },
    previous_metrics: { opening_time: ticksMetric(12) },
    kind: "broken",
    ...overrides,
  });
  return [
    change(901, m.storyFastestFlushDoor(), {}),
    change(906, `${m.storyFastestFlushDoor()} (${m.storyNoSlime()})`, {}),
    change(907, m.storyFastest33PistonDoor(), {
      kind: "tied",
      holder_build_ids: [iris.build_id, slim.build_id],
      holders: [iris, slim],
      previous_metrics: { opening_time: ticksMetric(8) },
    }),
    change(908, m.storyFirstIris(), {
      holder_build_ids: [slim.build_id],
      holders: [slim],
      metrics: { opening_time: ticksMetric(14) },
    }),
  ];
}

/** A door record at one opening, held by an expandable door, and one nobody holds. */
export function openingRecords(): OpeningRecord[] {
  const base: OpeningRecord = {
    category: { category: "door", edition: "Java", opening: "5x3x1", door_orientation: "Door" },
    criterion: "smallest",
    catalogue_name: fixtureName(m.storySmallestFlushDoor()),
    record_id: null,
    published: false,
    holders: [buildScenarios().listedAtOpening],
    no_holder: null,
  };
  return [base, { ...base, holders: [] }];
}

/** A 3×3 and a 3×3×3 door's category, with the doors at sizes around them. */
export function doorSizes(): { category: CategorySearch; sizes: SizeRecord[] }[] {
  const builds = buildFixtures().map(holderOf);
  const size = (width: number, height: number, depth: number, index = 0): SizeRecord => ({
    opening: [width, height, depth],
    catalogue_name: fixtureName(m.storySmallestFlushDoor()),
    record_id: index % 3 === 2 ? null : 920 + index,
    volume: (width + 2) * (height + 2) * (depth + 1),
    holders: builds.slice(index % 2, 2),
  });
  const category: CategorySearch = {
    category: "door",
    edition: "Java",
    door_orientation: "Door",
    pattern_slug: ["regular"],
  };
  const deep = [size(3, 3, 3), size(6, 6, 7)];
  const flat = Array.from({ length: 40 }, (_, index) =>
    size((index % 8) + 1, Math.floor(index / 8) + 1, 1, index),
  );
  return [
    {
      category: { ...category, opening: "3x3x1" },
      sizes: [...flat, size(10, 3, 1), size(12, 12, 1), ...deep],
    },
    { category: { ...category, opening: "3x3x3" }, sizes: [size(3, 3, 1), ...deep] },
  ];
}

/** Ranges of sizes, a door holding each. */
export const doorSizeRows = (): DoorSizeRow[] =>
  buildFixtures().map((holder, index) => ({
    id: String(index),
    sizes: m.recordsSpanFrom({ size: `${String(index + 4)}×3` }),
    volume: { minimum: 120 + index * 60, maximum: null },
    holders: [holder],
  }));

/** A search hit of each kind, with the words that matched. */
export function searchHits(): SearchResultPage["items"] {
  const { standard } = buildScenarios();
  const [span] = buildSpans();
  const [region] = span?.regions ?? [];
  if (!span || !region) throw new Error("The workbench needs a span fixture.");
  const title = m.storyFastestFlushDoor();
  return [
    {
      resource_kind: "build",
      score: 1,
      build: standard,
      evidence: [{ field: "creator", text: "CircuitSage", spans: [[0, 7]] }],
    },
    {
      resource_kind: "record",
      score: 0.8,
      record: {
        record_id: 901,
        catalogue_name: fixtureName(title),
        build_id: 1,
        criterion: "fastest",
        edition: "Java",
        release: { version_id: 7, major: 1, minor: 21, patch: 7 },
        metrics: { opening_time: ticksMetric(8) },
        holders: [holderOf(standard)],
        variants: [
          {
            record_id: 906,
            catalogue_name: fixtureName(title, m.storyNoSlime()),
            release: null,
          },
        ],
        more_variants: true,
      },
    },
    {
      resource_kind: "span",
      score: 0.7,
      span: {
        ...pick(span, ["record_id", "catalogue_name", "edition", "span"]),
        release: span.release ?? null,
        opening: null,
        ranges: [{ region, holders: [holderOf(standard)], volume: { minimum: 80, maximum: 140 } }],
        remaining_ranges: 2,
      },
    },
    {
      resource_kind: "metadata",
      score: 0.5,
      metadata: {
        id: "tag:1",
        title: m.storyFullSeamless(),
        metadata_kind: "restriction",
        slug: "full-seamless",
        description: null,
        aliases: [],
      },
    },
  ];
}

/** Two editions' releases, for pickers of a record scope. */
export const recordEditions = (): RecordEditionReleases[] =>
  (["Java", "Bedrock"] as const).map((edition, index) => {
    const release = { version_id: 7 + index, major: 1, minor: 21, patch: 7 };
    return {
      edition,
      aliases: [{ key: "up_to_date", release }],
      releases: [release, { version_id: 3 + index, major: 1, minor: 20, patch: 4 }],
      searchable_scopes: ["all_time", "up_to_date"],
    };
  });

const nineteenOnward = {
  first: { edition: "Java" as const, major: 1, minor: 19, patch: 0 },
  last: { edition: "Java" as const, major: 1, minor: 21, patch: 7 },
  through_newest: true,
};

const nineteenToTwenty = {
  ...nineteenOnward,
  last: { edition: "Java" as const, major: 1, minor: 20, patch: 4 },
  through_newest: false,
};
const release1204 = { version_id: 4, major: 1, minor: 20, patch: 4 };
/** A title's name, as the catalogue names a record: its family narrowed by its restrictions. */
export const irisName = (restrictions: string[]) =>
  restrictions.length === 0
    ? m.storySmallestIris()
    : `${m.storySmallestIris()} (${restrictions.join(", ")})`;

const irisCategory = (restrictions: string[]) =>
  [m.storyIrisDoor(), restrictions.join(", ")].filter(Boolean).join(" · ");

const irisTitle = (
  record_id: number,
  restrictions: string[],
  scope: Partial<Holding>,
): Holding => ({
  record_id,
  catalogue_name: fixtureName(irisName(restrictions)),
  unrestricted_name: fixtureName(m.storySmallestIris()),
  category_name: fixtureName(irisCategory(restrictions)),
  restrictions,
  edition: "Java",
  criterion: "smallest",
  since: "2025-11-02T00:00:00Z",
  headline: true,
  ...scope,
});

/**
 * The records the door holds: one fastest record held now, and a group of smallest records
 * held now, in older releases and formerly, each narrowed by different restrictions.
 */
const restrictionGroups = (): RestrictionGroup[] => [
  {
    name: fixtureName(m.storyFastestFlushDoor()),
    criterion: "fastest",
    edition: "Java",
    holdings: [
      {
        record_id: 901,
        catalogue_name: fixtureName(m.storyFastestFlushDoor()),
        unrestricted_name: fixtureName(m.storyFastestFlushDoor()),
        category_name: fixtureName(m.storyFlushDoor()),
        edition: "Java",
        criterion: "fastest",
        all_time: true,
        aliases: ["up_to_date"],
        releases: [nineteenOnward],
        since: "2026-01-12T00:00:00Z",
        headline: true,
      },
    ],
  },
  {
    name: fixtureName(m.storySmallestIris()),
    criterion: "smallest",
    edition: "Java",
    holdings: [
      irisTitle(902, [m.storyNoSlime(), m.storyNoObservers()], {
        all_time: true,
        aliases: ["up_to_date"],
        releases: [nineteenOnward],
      }),
      irisTitle(903, [m.storyNoSlime()], { releases: [nineteenToTwenty], release: release1204 }),
      irisTitle(904, [m.storyNoObservers()], {
        releases: [nineteenToTwenty],
        release: release1204,
      }),
      irisTitle(905, [], { until: "2026-01-05T00:00:00Z" }),
    ],
  },
];

/** The sizes the door wins in a record over many sizes. */
const buildSpans = (): MultiSizeHolding[] => [
  {
    record_id: 910,
    catalogue_name: fixtureName(m.storySmallestThreeHigh()),
    edition: "Java",
    release: null,
    build_id: 1,
    span: { shape: "height", size: 3 },
    regions: [
      {
        domain: { origin: [2, 3, 1], steps: [{ delta: [1, 0, 0], last: 3 }] },
        ranking: { holder_ids: [1] },
        configurations: [[1, 0]],
      },
      {
        domain: { origin: [7, 3, 1], steps: [{ delta: [1, 0, 0], last: null }] },
        ranking: { holder_ids: [1] },
        configurations: [[1, 0]],
      },
    ],
  },
];

const credit = (name: string, creditId: string, nameId: number): PublicBuildCredit => ({
  name,
  kind: "name",
  username: null,
  role: "creator",
  attribution: "explicit",
  account_id: null,
  credit_id: creditId,
  name_id: nameId,
});

/** What a creator's page counts: builds by year, and records with their holders. */
export function creatorStats(): CreatorStats {
  const [copper] = buildFixtures();
  if (!copper) throw new Error("The workbench needs a build fixture.");
  return {
    build_count: 3,
    builds_by_year: [
      { year: 2026, count: 2 },
      { year: 2024, count: 1 },
    ],
    records: restrictionGroups().map((group) => ({
      ...group,
      holdings: group.holdings
        .filter((title) => title.releases !== undefined)
        .map((title) => ({ ...title, build_id: copper.id })),
    })),
    multi_size_records: buildSpans().map((span) => ({ ...span, build_id: copper.id })),
    record_holders: [holderOf(copper)],
    record_builds: 2,
    collaborators: [{ name: "红石猫", account_id: null, shared_builds: 1 }],
  };
}

/** Whole build pages: a door with everything filled in, and a bare extender awaiting review, and a flying machine. */
export function buildDetailScenarios(): Record<"door" | "extender" | "flyingMachine", BuildDetail> {
  const [copper, , slim] = buildFixtures() as [
    PublicBuildSummary,
    PublicBuildSummary,
    PublicBuildSummary,
  ];
  const base = {
    restrictions: {},
    description: null,
    links: { world_downloads: [], schematics: [] },
    media: [],
    submitted_at: "2026-01-12T00:00:00Z",
  };
  return {
    door: {
      ...copper,
      ...base,
      closing_time: 10,
      version_spec: { java: { include: [{ from: "1.16", to: "1.20.4" }, { from: "1.21" }] } },
      version_ranges: [
        {
          first: { edition: "Java", major: 1, minor: 16, patch: 0 },
          last: { edition: "Java", major: 1, minor: 20, patch: 4 },
        },
        {
          first: { edition: "Java", major: 1, minor: 21, patch: 0 },
          last: { edition: "Java", major: 26, minor: 3, patch: 0 },
          through_newest: true,
        },
      ],
      catalogue_name: fixtureName(
        copper.catalogue_name.formal.first_line,
        m.storyFullFlushSeamless(),
      ),
      credits: [credit("CircuitSage", "d1", 7), { ...credit("红石猫", "d2", 8), role: "layout" }],
      tags: [
        { key: "seamless", name: m.storySeamless(), value: null, unit: null },
        { key: "closing_delay", name: m.storyClosingDelay(), value: "4", unit: "gt" },
      ],
      unofficial_tags: [m.storyUnofficialTag()],
      details: {
        category: "door",
        form: { kind: "fixed" },
        door_dimensions: { width: 5, height: 5, depth: 1 },
        orientation: "Door",
        patterns: [m.storyFullSeamless()],
        visible_opening_time: 6,
        visible_closing_time: 9,
      },
      restrictions: { wiring: [m.storyNoObservers()], component: [m.storyNoSlime()] },
      description: m.storyBuildDescription(),
      media: [
        { kind: "render", url: "/fixtures/copper-door.svg", width: 640, height: 400 },
        { kind: "image", url: "/fixtures/iris-door.svg", width: 640, height: 400 },
      ],
      links: {
        world_downloads: ["https://downloads.fixture.invalid/copper-bolt.zip"],
        schematics: ["https://downloads.fixture.invalid/copper-bolt.litematic"],
      },
      approved_at: "2026-01-14T00:00:00Z",
      records: restrictionGroups(),
      multi_size_records: buildSpans(),
      schematics: {
        count: 1,
        primary: null,
        door_cycle: {
          uses: [
            { tick: 0, position: [0, 1, 0] },
            { tick: 20, position: [0, 1, 0] },
          ],
          opening_time: 12,
          closing_time: 9,
        },
        timing_disputed: true,
      },
      sponsor: {
        installation_id: "story-sponsor",
        display_name: m.storyCoppercraft(),
        address: "play.coppercraft.example",
        description: m.storySponsorDescription(),
        website_url: "https://coppercraft.example/",
      },
      viewer: {
        edit_mode: "propose",
        can_edit: false,
        can_change_category: false,
        can_merge: false,
        take_down_reasons: [],
        can_review: false,
        can_download_private_schematics: false,
        can_measure_timing: true,
        followed_account_subscription_ids: {},
        ballot: null,
      },
    },
    extender: {
      ...slim,
      ...base,
      status: "pending",
      preview: image("/fixtures/slim-extender.svg"),
      details: {
        category: "extender",
        orientation: null,
        patterns: [],
        extension_length: 3,
        extender_type: null,
        extension_time: 4,
        retraction_time: null,
        extension_reset_time: null,
        retraction_reset_time: null,
      },
    },
    flyingMachine: {
      ...slim,
      ...base,
      catalogue_entries: [
        {
          catalogue: "fmdb",
          label: "Flying Machine DB",
          reference: "FM-2005",
          url: "https://flying-machine-db.vercel.app/?id=2005",
        },
      ],
      schematics: {
        count: 0,
        primary: null,
        starts: [
          {
            displacement: [1, 0, 0],
            launch: {
              steps: [
                { action: "power", tick: 0, position: [0, 2, 1], duration: 2 },
                { action: "update", tick: 4, position: [3, 0, 1] },
              ],
            },
          },
          {
            displacement: [-1, 0, 0],
            launch: { steps: [{ action: "update", tick: 0, position: [5, 0, 1] }] },
          },
        ],
      },
      details: {
        category: "flying_machine",
        modes: ([1, -1] as const).map((step) => ({
          displacement: [step, 0, 0],
          direction: "horizontal",
          cycle_time: 10,
          speed: 2,
          push_limit: 12,
          pinhole_size: 18,
        })),
        piston_count: 4,
      },
    },
  };
}

type VersionsScenario = Pick<
  BuildDetail,
  "id" | "compatibility_evidence" | "version_ranges" | "version_spec"
>;

/** Build 8785's Versions section with no failures reported, with one, and with a result awaiting a moderator. */
export function buildVersionScenarios(): Record<
  "untested" | "tested" | "unconfirmed",
  { build: VersionsScenario; results?: VersionResults; signedIn: boolean }
> {
  const java = (minor: number, patch: number, major = 1): MinecraftVersion => ({
    edition: "Java",
    major,
    minor,
    patch,
  });
  const range = (first: MinecraftVersion, last = first, newest = false): ReleaseRange => ({
    first,
    last,
    ...(newest ? { through_newest: true } : {}),
  });
  const base = {
    id: 8785,
    version_spec: { java: {} },
  };
  const submitted: CompatibilityRun = {
    releases: range(java(20, 4)),
    result: "works",
    evidence: [
      {
        releases: range(java(20, 4)),
        origin: "submission_date",
        reported_at: "2024-02-02T00:00:00Z",
      },
    ],
  };
  const untested = {
    ...base,
    version_ranges: [range(java(20, 4), java(3, 0, 26), true)],
    compatibility_evidence: [
      submitted,
      {
        releases: range(java(20, 5), java(3, 0, 26), true),
        result: "assumed",
        evidence: [
          {
            releases: range(java(20, 5), java(3, 0, 26), true),
            origin: "assumed",
            basis_version: "Java 1.20.4",
            reported_at: "2024-02-02T00:00:00Z",
          },
        ],
      },
    ],
  } satisfies VersionsScenario;
  const tested = {
    ...base,
    version_ranges: [range(java(20, 4), java(21, 4))],
    compatibility_evidence: [
      submitted,
      {
        releases: range(java(20, 5), java(21, 3)),
        result: "assumed",
        evidence: [
          {
            releases: range(java(20, 5), java(21, 3)),
            origin: "assumed",
            basis_version: "Java 1.20.4",
          },
        ],
      },
      {
        releases: range(java(21, 4)),
        result: "works",
        evidence: [
          {
            releases: range(java(21, 4)),
            origin: "attested",
            reported_by: "SoulBanished",
            reported_at: "2025-03-02T00:00:00Z",
          },
        ],
      },
      {
        releases: range(java(21, 5)),
        result: "fails",
        evidence: [
          {
            releases: range(java(21, 5)),
            origin: "incompatible",
            reported_by: "lum3nd0",
            reported_at: "2025-06-20T00:00:00Z",
          },
        ],
      },
    ],
  } satisfies VersionsScenario;
  return {
    untested: { build: untested, signedIn: false },
    tested: { build: tested, signedIn: true },
    unconfirmed: {
      build: untested,
      results: {
        can_decide: true,
        pending: [{ build_id: 8785, version: "Java 1.21.4", works: 2, fails: 1 }],
      },
      signedIn: true,
    },
  };
}
