import { recordCriterionLabel } from "@/locales/vocabulary.gen";
import { omit, pick } from "es-toolkit";
import * as m from "@/locales/messages.gen";
import type {
  ExpandableSummary,
  OpeningCheck,
  MeasuredBuilds,
  BuildDetail,
  BuildSpan,
  BuildTitle,
  CandidateGap,
  CollectionSummary,
  CompatibilityRun,
  CreatorStats,
  CreditedNameSummary,
  PublicBuildCredit,
  PublicBuildMention,
  PublicBuildSummary,
  RecordView,
  PublicRecordSummary,
  RecordCriterion,
  RecordHolderPeriod,
  RecordHolderSummary,
  RecordFamily,
  RecordMetric,
  MinecraftVersion,
  ReleaseRange,
  VersionResults,
  SpanRecordLink,
} from "@/generated/types.gen";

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
    category: "Door",
    dimensions: { width: 9, height: 7, depth: 4 },
    creators: [],
    tags: [],
    preview: null,
    version_spec: null,
    compatibility: { editions: [{ edition: "Java", claims: [] }] },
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
      category: "Extender",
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
      category: "Extender",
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
export function seriesSpanFixtures(): Record<string, SpanRecordLink[]> {
  const catalogue_name = fixtureName(m.storyIrisDoor());
  return {
    911: [
      { record_id: 5, catalogue_name, span: { shape: "height", size: 3 } },
      { record_id: 6, catalogue_name, span: { shape: "square" } },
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

const gap = (build_id: number, field: CandidateGap["field"]): CandidateGap => ({
  build_id,
  field,
});

function history(): RecordHolderPeriod[] {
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
    const [period] = history();
    return {
      ...(period ?? { build_ids: [] }),
      held_from: start(2021 + index),
      held_until: index === all.length - 1 ? null : start(2022 + index),
      ...(ticks === null ? { metrics: {} } : { metrics: { opening_time: ticksMetric(ticks) } }),
    };
  });

/** Holder history whose periods name only build numbers, as older records do. */
export const unnamedHistory = (): RecordHolderPeriod[] =>
  history().map((period) => omit(period, ["holders", "metrics"]));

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

/** Whole record pages, one per layout the page can take. */
export function recordDetailScenarios() {
  const { standard, noPreview, unknownMeasurements, crowded } = buildScenarios();
  // The standard build's own page, as the API sends a sole holder's.
  const holder = buildDetailScenarios().door;
  const title = m.storyFastestFlushDoor();
  const base = (id: number, overrides: Partial<PublicRecordSummary> = {}) =>
    record(id, title, {
      catalogue_name: fixtureName(title, m.storyFullFlushSeamless()),
      ...overrides,
    });
  return {
    single: recordDetail(base(30), [standard], {
      holder,
      tag_links: [
        {
          key: "full_seamless",
          name: m.storyFullSeamless(),
          kind: "pattern",
          slug: "full-seamless",
        },
      ],
      history: history(),
      criteria: [
        { record_id: 30, catalogue_name: fixtureName(title), criterion: "fastest" },
        {
          record_id: 905,
          catalogue_name: fixtureName(m.storySmallestFlushDoor()),
          criterion: "smallest",
        },
      ],
      releases: [
        {
          releases: [
            { version_id: 8, major: 1, minor: 21, patch: 8 },
            { version_id: 7, major: 1, minor: 21, patch: 7 },
          ],
          span: {
            first: { edition: "Java", major: 1, minor: 21, patch: 7 },
            last: { edition: "Java", major: 1, minor: 21, patch: 8 },
            through_newest: true,
          },
          holder_build_ids: [standard.id],
          holders: [holderOf(standard)],
          metrics: { opening_time: ticksMetric(8) },
        },
        {
          releases: [{ version_id: 6, major: 1, minor: 21, patch: 6 }],
          span: {
            first: { edition: "Java", major: 1, minor: 21, patch: 6 },
            last: { edition: "Java", major: 1, minor: 21, patch: 6 },
          },
          holder_build_ids: [standard.id, crowded.id],
          holders: [holderOf(standard), holderOf(crowded)],
          metrics: { opening_time: ticksMetric(12) },
        },
      ],
    }),
    shared: recordDetail(base(31), [standard, crowded]),
    sharedUndated: recordDetail(base(32), [standard, unknownMeasurements], {
      gaps: [gap(unknownMeasurements.id, "completion_at")],
    }),
    changeable: recordDetail(base(33, { refresh_pending: true }), [standard], {
      holder,
      tied_builds: [noPreview],
      contender_builds: [unknownMeasurements],
      gaps: [gap(unknownMeasurements.id, "opening"), gap(unknownMeasurements.id, "closing")],
    }),
    retired: recordDetail(base(34), [], { retired_at: "2026-02-03T00:00:00Z", history: history() }),
    noHolders: recordDetail(base(35), []),
    // A history and one run of releases, both of which the page leaves out for "first".
    first: recordDetail(
      base(37, {
        criterion: "first",
        metrics: { completion_at: { value: "2025-03-01", unit: "date", display: "Mar 1, 2025" } },
      }),
      [standard],
      { holder, history: history() },
    ),
    smallest: recordDetail(
      base(38, { criterion: "smallest", metrics: { volume: blocksMetric(252) } }),
      [standard],
      { holder },
    ),
    // Both boundary points, steps that only improve a later timing, and a hidden holder.
    frontier: recordDetail(base(36, { criterion: "frontier" }), frontierHolders(), {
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
    }),
  };
}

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
  scope: Partial<BuildTitle>,
): BuildTitle => ({
  record_id,
  catalogue_name: fixtureName(irisName(restrictions)),
  family: fixtureName(m.storySmallestIris()),
  category: fixtureName(irisCategory(restrictions)),
  restrictions,
  edition: "Java",
  criterion: "smallest",
  since: "2025-11-02T00:00:00Z",
  headline: true,
  ...scope,
});

/**
 * The records the door holds: one fastest record held now, and a family of smallest records
 * held now, in older releases and formerly, each narrowed by different restrictions.
 */
const buildRecordFamilies = (): RecordFamily[] => [
  {
    name: fixtureName(m.storyFastestFlushDoor()),
    criterion: "fastest",
    edition: "Java",
    titles: [
      {
        record_id: 901,
        catalogue_name: fixtureName(m.storyFastestFlushDoor()),
        family: fixtureName(m.storyFastestFlushDoor()),
        category: fixtureName(m.storyFlushDoor()),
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
    titles: [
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
const buildSpans = (): BuildSpan[] => [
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
        resolution: { holder_ids: [1] },
        configurations: [[1, 0]],
      },
      {
        domain: { origin: [7, 3, 1], steps: [{ delta: [1, 0, 0], last: null }] },
        resolution: { holder_ids: [1] },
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

/** A credited name's page: builds with credits, a yearly count, records, and unclaimed credits. */
export function creatorFixtures() {
  const [copper, iris, slim] = buildFixtures() as [
    PublicBuildSummary,
    PublicBuildSummary,
    PublicBuildSummary,
  ];
  const builds = [
    { ...copper, credits: [credit("CircuitSage", "c1", 7), credit("红石猫", "c2", 8)] },
    { ...iris, credits: [credit("CircuitSage", "c3", 7)] },
    { ...slim, credits: [credit("CircuitSage", "c4", 7)] },
  ];
  const stats: CreatorStats = {
    build_count: builds.length,
    builds_by_year: [
      { year: 2026, count: 2 },
      { year: 2024, count: 1 },
    ],
    records: buildRecordFamilies().map((family) => ({
      ...family,
      titles: family.titles
        .filter((title) => title.releases !== undefined)
        .map((title) => ({ ...title, build_id: copper.id })),
    })),
    span_records: buildSpans().map((span) => ({ ...span, build_id: copper.id })),
    record_holders: [holderOf(copper)],
    record_builds: 2,
    collaborators: [{ name: "红石猫", account_id: null, shared_builds: 1 }],
  };
  const name: CreditedNameSummary = {
    id: 7,
    name: "CircuitSage",
    stats,
    owners: [],
    unlinked_credits: builds.map((build) => ({
      credit_id: build.credits[0]?.credit_id ?? "",
      role: "creator",
      build: { id: build.id, catalogue_name: build.catalogue_name },
    })),
    unattributed_builds: builds.length,
    viewer: null,
  };
  const newcomer: CreditedNameSummary = {
    ...name,
    stats: {
      build_count: 0,
      builds_by_year: [],
      record_builds: 0,
      records: [],
      span_records: [],
      record_holders: [],
      collaborators: [],
    },
    unlinked_credits: [],
    unattributed_builds: 0,
  };
  return {
    builds,
    stats,
    name,
    signedIn: { ...name, viewer: { pending_credit_ids: [] } },
    pending: {
      ...name,
      viewer: { pending_credit_ids: name.unlinked_credits.map((c) => c.credit_id) },
    },
    // Two people credited as CircuitSage, and one build no public profile owns.
    shared: {
      ...name,
      owners: [
        {
          account_id: "00000000-0000-4000-8000-000000000001",
          name: "Sage",
          avatar_url: null,
          build_count: 1,
        },
        {
          account_id: "00000000-0000-4000-8000-000000000002",
          name: "Circuit",
          avatar_url: null,
          build_count: 1,
        },
      ],
      unlinked_credits: name.unlinked_credits.slice(1, 2),
      unattributed_builds: 1,
    },
    // One person owns every build credited as CircuitSage.
    soleOwner: {
      ...name,
      owners: [
        {
          account_id: "00000000-0000-4000-8000-000000000001",
          name: "Sage",
          avatar_url: null,
          build_count: builds.length,
        },
      ],
      unlinked_credits: [],
      unattributed_builds: 0,
    },
    newcomer,
  };
}

/** Whole build pages: a door with everything filled in, and a bare extender awaiting review. */
export function buildDetailScenarios(): Record<"door" | "extender", BuildDetail> {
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
      version_spec: "Java 1.16 - 1.20.4, 1.21+",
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
        category: "Door",
        form: { kind: "fixed" },
        door_dimensions: { width: 5, height: 5, depth: 1 },
        orientation: m.storyOrientationFlush(),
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
      records: buildRecordFamilies(),
      span_records: buildSpans(),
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
        can_review: false,
        can_download_private_schematics: false,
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
        category: "Extender",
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
  };
}

type VersionsScenario = Pick<
  BuildDetail,
  "id" | "compatibility_evidence" | "version_ranges" | "compatibility"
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
    compatibility: { editions: [{ edition: "Java" as const, claims: [] }] },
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
