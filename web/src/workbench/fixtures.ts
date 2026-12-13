import { recordCriterionLabel } from "@/locales/vocabulary.gen";
import { omit, pick } from "es-toolkit";
import * as m from "@/locales/messages.gen";
import type {
  BuildDetail,
  CandidateGap,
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
  RecordMetric,
  RecordSeries,
  SeriesRecord,
} from "@/generated/types.gen";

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
 * Series for the series list: a door pattern at three sizes, one with a co-holder and one with
 * no holder, an extender series named by length, and a frontier series.
 */
export function recordSeriesFixtures(): RecordSeries[] {
  const [copper, iris, extender] = seriesHolders();
  return [
    series(911, fixtureName(m.storyObserverlessIris(), m.storyFullFlushSeamless()), [
      smallest(911, m.storySmallestIris(), [copper], 96, door(2)),
      smallest(912, m.storySmallestIris(), [iris, copper, extender], 180, door(3)),
      smallest(913, m.storySmallestIris(), [], 320, door(4)),
    ]),
    {
      ...series(921, fixtureName(m.storySlimExtender()), [
        smallest(921, m.storySlimExtender(), [extender], 24, { door_opening: null, length: 2 }),
        smallest(922, m.storySlimExtender(), [extender], 45, { door_opening: null, length: 3 }),
      ]),
      build_kind: "extender",
    },
    series(931, fixtureName(m.storyObserverlessIris()), [
      frontier(931, door(2), [
        [96, [40, 30], [copper]],
        [140, [24, 30], [iris]],
        [160, [24, 20], [extender]],
        [300, [8, 12], [iris, copper]],
      ]),
      frontier(932, door(3), [
        [180, [60, 40], [iris]],
        [420, [16, 16], [copper]],
      ]),
      frontier(933, door(4), []),
    ]),
  ];
}

/** Series under a filter that keeps one opening size, so most come down to one record. */
export function oneSizeSeriesFixtures(): RecordSeries[] {
  const [copper, iris, extender] = seriesHolders();
  const patterns: [string, PublicBuildMention[]][] = [
    [m.storyIrisDoor(), [copper]],
    [m.storyFlushPistonDoor(), [iris]],
    [m.storySpiralDoor(), [extender]],
    [m.storyCopperDoor(), []],
    [m.storySmallestIris(), [copper]],
  ];
  return [
    ...patterns.map(([pattern, holders], index) =>
      series(940 + index, fixtureName(pattern), [
        smallest(940 + index, pattern, holders, 120 + index * 30, door(3)),
      ]),
    ),
    series(950, fixtureName(m.storyObserverlessIris(), m.storyFullFlushSeamless()), [
      smallest(950, m.storySmallestIris(), [iris, copper], 180, door(3)),
    ]),
  ];
}

function seriesHolders() {
  return buildFixtures().map((build) => ({
    ...holderOf(build),
    given_name: build.given_name,
  })) as [PublicBuildMention, PublicBuildMention, PublicBuildMention];
}

function series(
  id: number,
  catalogue_name: RecordSeries["catalogue_name"],
  records: SeriesRecord[],
): RecordSeries {
  return {
    build_kind: "door",
    edition: "Java",
    series_id: id,
    catalogue_name,
    changed_at: "2026-01-12T00:00:00Z",
    records,
  };
}

function smallest(
  id: number,
  name: string,
  holders: PublicBuildMention[],
  volume: number,
  size: Pick<SeriesRecord, "door_opening" | "length">,
): SeriesRecord {
  return {
    record_id: id,
    catalogue_name: fixtureName(name),
    criterion: "smallest",
    metrics: { volume: blocksMetric(volume) },
    holders,
    ...size,
  };
}

function door(width: number): Pick<SeriesRecord, "door_opening" | "length"> {
  return { door_opening: { width, height: width, depth: 1 }, length: null };
}

/** A frontier record whose points are `[volume, timings, holders]`, smallest first. */
function frontier(
  id: number,
  size: Pick<SeriesRecord, "door_opening" | "length">,
  points: [number, number[], PublicBuildMention[]][],
): SeriesRecord {
  return {
    record_id: id,
    catalogue_name: fixtureName(m.storyObserverlessIris()),
    criterion: "frontier",
    metrics: {},
    holders: [...new Set(points.flatMap(([, , holders]) => holders))],
    ...size,
    frontier: points.map(([volume, timings, holders]) => ({ volume, timings, holders })),
  };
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

/** Holder history whose periods name only build numbers, as older records do. */
export const unnamedHistory = (): RecordHolderPeriod[] =>
  history().map((period) => omit(period, ["holders", "metrics"]));

/** Whole record pages, one per layout the page can take. */
export function recordDetailScenarios() {
  const { standard, noPreview, unknownMeasurements, crowded } = buildScenarios();
  const title = m.storyFastestFlushDoor();
  const base = (id: number, overrides: Partial<PublicRecordSummary> = {}) =>
    record(id, title, {
      catalogue_name: fixtureName(title, m.storyFullFlushSeamless()),
      ...overrides,
    });
  return {
    single: recordDetail(base(30), [standard], {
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
      tied_builds: [noPreview],
      contender_builds: [unknownMeasurements],
      gaps: [gap(unknownMeasurements.id, "opening"), gap(unknownMeasurements.id, "closing")],
    }),
    retired: recordDetail(base(34), [], { retired_at: "2026-02-03T00:00:00Z", history: history() }),
    noHolders: recordDetail(base(35), []),
    // Both boundary points, and steps that only improve a later timing.
    frontier: recordDetail(base(36, { criterion: "frontier" }), [], {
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
    records_held: [
      { id: 901, catalogue_name: fixtureName(m.storyFastestFlushDoor()), edition: "Java" },
      { id: 902, catalogue_name: fixtureName(m.storySmallestIris()), edition: "Java" },
    ],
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
      records_held: [],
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
      records_held: [
        {
          record_id: 901,
          catalogue_name: fixtureName(m.storyFastestFlushDoor()),
          edition: "Java",
          criterion: "fastest",
          all_time: true,
          aliases: ["up_to_date"],
          releases: [
            {
              first: { edition: "Java", major: 1, minor: 19, patch: 0 },
              last: { edition: "Java", major: 1, minor: 21, patch: 7 },
              through_newest: true,
            },
          ],
          since: "2026-01-12T00:00:00Z",
          headline: true,
        },
      ],
      records_former: [
        {
          record_id: 902,
          catalogue_name: fixtureName(m.storySmallestIris()),
          edition: "Java",
          criterion: "smallest",
          since: "2025-11-02T00:00:00Z",
          until: "2026-01-05T00:00:00Z",
        },
      ],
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
