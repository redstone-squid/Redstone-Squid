import { readFileSync } from "node:fs";
import { text as readText } from "node:stream/consumers";
import { createServer } from "node:http";
import type { IncomingMessage, ServerResponse } from "node:http";
import { pick } from "es-toolkit";
import { ACCESS_PERMISSIONS, routeAccess } from "./access";
import { routeCollections } from "./collections";
import { routeDrafts } from "./drafts";
import { creatorFollow, recordFollow, routeSettings } from "./settings";
import { routeTags } from "./tags";
import { routePolls } from "./polls";

import type {
  BuildDetail,
  CompatibilityReportRequest,
  CompatibilityReportResult,
  CreatorSuggestionDetail,
  DraftSummaryResponse,
  InboxNotificationDetail,
  QueueLinks,
  RecalculationProposalResponse,
  RecordPreview,
  CatalogueIssue,
  ReviewIndex,
  ReviewItem,
  OneOffNameView,
  ReviewedNameView,
  SplitDraft,
  MappingResponse,
  SubmissionView,
  ReportGroupView,
  ReportInput,
  VersionResults,
  VoteSessionDetail,
  PublicBuildSummary,
  SearchResultPage as SearchPage,
  BuildsListResponse,
  BuildsChoicesResponse,
  BuildsCreatorsResponse,
  BuildsOpeningsResponse,
  RecordsListResponse,
  BuildSchematicsListResponse,
  SchematicSummary,
  ProblemDetail,
  PublicMultiSizeRecord,
  RecordView,
  PublicRecordSummary,
  RecordCategoryChoices,
  RecordHolderChange,
  RecordEditionReleases,
  BrowserProvider,
  PrivacyNoticeDetail,
  SessionSnapshot,
  SearchSuggestions,
  SuggestionPage,
  SavedFilterDetail,
  HeldRegion,
  OpeningRecord,
  OpeningCheck,
  OpeningRecordDetail,
  OpeningRecords,
  OpeningSizes,
  SizeRecord,
} from "@/generated/types.gen";

// Deterministic public catalogue data for browser checks; this is not a full API emulator.
const port = Number(process.env.FIXTURE_API_PORT ?? 8787);
const fixtureName = (first_line: string, second_line: string | null = null) => ({
  formal: { first_line, second_line },
  inline: second_line === null ? first_line : `${first_line} (${second_line})`,
});

const frozenDate = "2026-08-10T12:00:00Z";

const builds = [
  {
    id: 1,
    revision: 3,
    catalogue_name: fixtureName("Copper Bolt 5×5"),
    given_name: "Thunderbolt",
    status: "approved",
    category: "door",
    dimensions: { width: 9, height: 7, depth: 4 },
    creators: [
      { name: "CircuitSage", creator_id: null },
      { name: "红石猫", creator_id: null },
      { name: "miki._,0826", creator_id: null },
    ],
    tags: [
      { key: "official_seamless", name: "Seamless", value: null, unit: null },
      { key: "closing_delay", name: "Closing delay", value: "4", unit: "gt" },
    ],
    preview: {
      kind: "render",
      url: "https://media.fixture.invalid/build-1.png",
      thumbnail_url: "https://media.fixture.invalid/square.webp",
      medium_url: "https://media.fixture.invalid/medium.webp",
    },
    version_spec: { java: {} },
    versions: ["Java 1.21.0", "Java 1.21.1"],
    version_ranges: [
      {
        first: { edition: "Java", major: 1, minor: 21, patch: 0 },
        last: { edition: "Java", major: 1, minor: 21, patch: 1 },
        through_newest: true,
      },
    ],
    opening_time: 8,
    closing_time: 10,
    created_at: "2026-08-01T09:00:00Z",
    updated_at: frozenDate,
    holds_record: true,
  },
  {
    id: 2,
    revision: 1,
    catalogue_name: fixtureName("Observerless Iris"),
    given_name: null,
    status: "approved",
    category: "entrance",
    dimensions: { width: 12, height: 12, depth: 5 },
    creators: [{ name: "Space Builder", creator_id: null }],
    tags: [],
    preview: { kind: "image", url: "https://media.fixture.invalid/broken.png" },
    version_spec: { bedrock: {} },
    versions: ["Bedrock 1.21.50"],
    version_ranges: [
      {
        first: { edition: "Bedrock", major: 1, minor: 21, patch: 50 },
        last: { edition: "Bedrock", major: 1, minor: 21, patch: 50 },
      },
    ],
    opening_time: 12,
    closing_time: 12,
    created_at: "2026-07-20T09:00:00Z",
    updated_at: null,
  },
  {
    id: 3,
    revision: 2,
    catalogue_name: fixtureName("Slim Piston Extender"),
    given_name: null,
    status: "approved",
    category: "extender",
    dimensions: { width: 3, height: 5, depth: 8 },
    creators: [{ name: "CircuitSage", creator_id: null }],
    tags: [],
    preview: null,
    version_spec: { java: {} },
    versions: ["Java 1.20.0"],
    version_ranges: [
      {
        first: { edition: "Java", major: 1, minor: 20, patch: 0 },
        last: { edition: "Java", major: 1, minor: 20, patch: 0 },
      },
    ],
    opening_time: null,
    closing_time: null,
    created_at: "2026-06-10T09:00:00Z",
    updated_at: null,
  },
] satisfies [PublicBuildSummary, PublicBuildSummary, PublicBuildSummary];

const detail: BuildDetail = {
  ...builds[0],
  submitted_at: builds[0].created_at,
  schematics: { count: 0, primary: null },
  compatibility_evidence: [
    {
      releases: {
        first: { edition: "Java", major: 1, minor: 21, patch: 0 },
        last: { edition: "Java", major: 1, minor: 21, patch: 0 },
      },
      result: "works",
      evidence: [
        {
          releases: {
            first: { edition: "Java", major: 1, minor: 21, patch: 0 },
            last: { edition: "Java", major: 1, minor: 21, patch: 0 },
          },
          origin: "submission_date",
        },
      ],
    },
    {
      releases: {
        first: { edition: "Java", major: 1, minor: 21, patch: 1 },
        last: { edition: "Java", major: 1, minor: 21, patch: 1 },
        through_newest: true,
      },
      result: "assumed",
      evidence: [
        {
          releases: {
            first: { edition: "Java", major: 1, minor: 21, patch: 1 },
            last: { edition: "Java", major: 1, minor: 21, patch: 1 },
            through_newest: true,
          },
          origin: "assumed",
          basis_version: "Java 1.21.0",
        },
      ],
    },
  ],
  details: {
    category: "door",
    form: { kind: "fixed" },
    door_dimensions: { width: 5, height: 5, depth: 1 },
    orientation: "Door",
    patterns: ["Flush", "Full seamless"],
    visible_opening_time: null,
    visible_closing_time: null,
  },
  restrictions: {
    wiring_placement_restrictions: ["No observers"],
    animated_restrictions: [],
    component_restrictions: ["No slime blocks"],
    miscellaneous_restrictions: [],
  },
  description:
    "A compact showcase door built for reliable survival use. The input line is exposed at the rear and the reset is fully automatic.",
  sponsor: {
    installation_id: "77777777-7777-4777-8777-777777777777",
    display_name: "Coppercraft",
    address: "play.coppercraft.example",
    description: "A public survival redstone server.",
    website_url: "https://coppercraft.example/",
  },
  media: [
    { kind: "render", url: "https://media.fixture.invalid/build-1.png" },
    { kind: "image", url: "https://media.fixture.invalid/build-1-alt.png" },
    { kind: "image", url: "http://unsafe.fixture/image.png" },
    { kind: "video", url: "https://video.example.org/watch/door" },
  ],
  original_message_url: "https://discord.com/channels/4000/5000/6000",
  links: {
    world_downloads: ["https://downloads.example.org/copper-bolt.zip"],
    schematics: ["https://downloads.example.org/copper-bolt.litematic"],
  },
};

const schematic = {
  id: 8,
  primary: true,
  format: "litematic",
  byte_size: 12544,
  dimensions: { width: 9, height: 7, depth: 4 },
  allocated_dimensions: { width: 9, height: 7, depth: 4 },
  block_count: 184,
  bounding_volume: 252,
  entity_count: 0,
  palette_size: 12,
  source_data_version: 3955,
  analyzer_version: "nucleation-0.11.0",
  analysis_schema_version: 1,
  license: "cc_by_4_0",
  license_url: "https://creativecommons.org/licenses/by/4.0/",
  download_url: "/v1/builds/1/schematics/8/content",
  view_url: "/v1/builds/1/schematics/8/view",
  attached_at: "2026-08-01T00:00:00Z",
  blocks: null,
} satisfies SchematicSummary;

// Build 2 opens on its schematic; its render is the preview the viewer already shows.
const schematicDetail: BuildDetail = {
  ...detail,
  ...builds[1],
  schematics: { count: 1, primary: schematic },
  media: [
    { kind: "render", url: "https://media.fixture.invalid/broken.png" },
    {
      kind: "video",
      url: "https://youtu.be/8j1c4iGM3yI",
      embed_url: "https://www.youtube-nocookie.com/embed/8j1c4iGM3yI",
    },
  ],
};

const records = [
  {
    record_id: 11,
    catalogue_name: {
      formal: {
        first_line: "Fastest Smallest 5×5 seamless door",
        second_line: "Observerless Directional",
      },
      inline: "Fastest Smallest Observerless 5×5 seamless door (Directional)",
    },
    criterion: "fastest_smallest",
    build_kind: "door",
    edition: "Java",
    category_id: 5,
    category_name: fixtureName("5×5 seamless door", "Observerless Directional"),
    series_id: 5,
    series_name: fixtureName("Seamless door", "Observerless Directional"),
    door_opening: { width: 5, height: 5, depth: 1 },
    release: null,
    status: "resolved",
    holder_build_ids: [1],
    holders: [
      {
        build_id: 1,
        catalogue_name: builds[0].catalogue_name,
        given_name: builds[0].given_name,
        creators: builds[0].creators,
        preview: builds[0].preview,
      },
    ],
    metrics: { opening_time: { value: 12, unit: "game_ticks", display: "12 gt" } },
    changed_at: frozenDate,
  },
  {
    record_id: 22,
    catalogue_name: fixtureName("Smallest piston extender", null),
    criterion: "smallest",
    build_kind: "extender",
    edition: "Java",
    release: { version_id: 7, major: 1, minor: 21, patch: 7 },
    category_id: 12,
    category_name: fixtureName("Piston extender"),
    series_id: 12,
    series_name: fixtureName("Piston extender"),
    length: 3,
    status: "resolved",
    holder_build_ids: [3],
    holders: [
      {
        build_id: 3,
        catalogue_name: builds[2].catalogue_name,
        creators: builds[2].creators,
        preview: null,
      },
    ],
    changed_at: frozenDate,
  },
] satisfies [PublicRecordSummary, PublicRecordSummary];

const recordDetail: RecordView = {
  ...pick(records[0], ["record_id", "catalogue_name", "criterion", "build_kind", "edition"]),
  ...pick(records[0], ["category_id", "metrics"]),
  release: null,
  holder_builds: [builds[0]],
  holder: detail,
  changed_at: frozenDate,
};
const fastestDoorRecord: RecordView = {
  ...recordDetail,
  record_id: 44,
  catalogue_name: fixtureName("Fastest 5×5 seamless door"),
  criterion: "fastest",
  metrics: { opening_time: { value: 8, unit: "game_ticks", display: "8 gt" } },
};
/** A 7×3 door's record, which Squid starts keeping once somebody follows it. */
const EXPANDABLE_BUILD_ID = 40;
const SAVED_OPENING_ID = 77;

function openingRecord(width: number, volume: number, height = 3): OpeningRecord {
  return {
    category: {
      category: "door",
      edition: "Java",
      opening: `${width}x${height}x1`,
      door_orientation: "Door",
      pattern_slug: ["regular"],
      restriction_slug: [],
    },
    criterion: "smallest",
    catalogue_name: fixtureName(`Smallest ${width}×${height} door`),
    record_id: null,
    published: false,
    holders: [
      {
        ...builds[0],
        scaling: {
          kind: "expandable",
          width: { formula: "w", minimum: 2, maximum: null, unbounded: true, step: 1 },
          height: {
            formula: `${height}`,
            minimum: height,
            maximum: height,
            unbounded: false,
            step: null,
          },
          depth: null,
          variants: 1,
          volume: "10w",
          at: { opening: [width, height, 1], supported: true, volume, opening_time: 12 },
        },
      },
    ],
    no_holder: null,
  };
}

/** A region of width-by-height openings that grows `widths` blocks wider, or endlessly when null. */
const heldRegion = (
  [width, height]: [number, number],
  widths: number | null,
  holder: number,
  volume: [number, number | null],
): HeldRegion => ({
  region: {
    domain: {
      origin: [width, height, 1],
      steps: widths === 0 ? [] : [{ delta: [1, 0, 0], last: widths }],
    },
    ranking: { holder_ids: [holder] },
    configurations: [[holder, widths === 0 ? null : 0]],
  },
  volume: { minimum: volume[0], maximum: volume[1] },
});

const expandableRecord: RecordView = {
  ...recordDetail,
  contenders: openingRecord(6, 60).category,
  record_id: 33,
  catalogue_name: fixtureName("Smallest 6×3 door"),
  criterion: "smallest",
  holder: {
    ...detail,
    media: [
      { kind: "image", url: "https://media.fixture.invalid/build-1-alt.png", alt: "Door open" },
    ],
  },
  holder_builds: [
    {
      ...builds[0],
      preview: null,
      catalogue_name: fixtureName("Expandable n×3 door"),
      dimensions: { width: 99, height: 3, depth: 1 },
      opening_time: 198,
    },
  ],
  multi_size_records: [
    {
      record_id: 5,
      catalogue_name: fixtureName("Smallest 3 high door"),
      edition: "Java",
      span: { shape: "height", size: 3 },
    },
  ],
};
/** Every fixture size `depth` deep from 2 to 9 wide, and a few that are 2 and 3 deep. */
const openingSizes = (depth: number): SizeRecord[] =>
  [
    ...[2, 3, 4, 5, 6, 7, 8, 9].flatMap((width) =>
      depth === 1 ? [2, 3, 5].map((height) => [width, height, 1]) : [],
    ),
    [3, 3, 3],
    [6, 3, 2],
  ].map(([width = 1, height = 1, deep = 1]) => ({
    opening: [width, height, deep],
    catalogue_name: fixtureName(`Smallest ${width}×${height} door`),
    record_id: width === 9 ? 33 : null,
    volume: 10 * width * deep,
    holders: builds.slice(0, width % 2 === 0 ? 1 : 2).map((build) => ({
      build_id: build.id,
      catalogue_name: build.catalogue_name,
      given_name: build.given_name,
      creators: build.creators,
      preview: build.preview,
    })),
  }));
const multiSizeRecord: PublicMultiSizeRecord = {
  record_id: 5,
  catalogue_name: fixtureName("Smallest 3 high door"),
  edition: "Java",
  release: null,
  span: { shape: "height", size: 3 },
  openings: {
    regions: [
      heldRegion([7, 3], null, 1, [180, null]),
      heldRegion([2, 3], 3, 1, [80, 140]),
      heldRegion([6, 3], 0, 2, [96, 96]),
    ],
    builds: builds.slice(0, 2),
  },
  tag_links: [],
  changed_at: "2026-12-01T00:00:00Z",
  retired: false,
};

function json(body: unknown, status = 200, contentType = "application/json"): Response {
  return Response.json(body, {
    status,
    headers: { "Content-Type": contentType, "Cache-Control": "no-store" },
  });
}

function problem(request: Request, status: number, code: string, field?: string): Response {
  const chinese = request.headers.get("Accept-Language")?.toLowerCase().startsWith("zh");
  const body: ProblemDetail = {
    type: `https://api.squid.test/problems/${code}`,
    title: chinese ? "目录请求无效" : "Catalogue request invalid",
    status,
    detail: chinese ? "请检查搜索语法后重试。" : "Check the search syntax and try again.",
    code: code as ProblemDetail["code"],
    ...(field !== undefined
      ? { context: { fields: [{ field, code: "invalid_value" as const }] } }
      : {}),
  };
  return Response.json(body, {
    status,
    headers: {
      "Content-Type": "application/problem+json",
      "Cache-Control": "no-store",
      "Request-Id": "fixture-error-001",
    },
  });
}

// A full page of doors before Copper Bolt lets navigation cross a real page boundary.
const doors = [
  ...Array.from({ length: 20 }, (_, index) => ({
    ...builds[0],
    id: 23 - index,
    catalogue_name: fixtureName(`Piston Door ${23 - index}`),
    given_name: null,
    preview: null,
  })),
  builds[0],
];

function buildPage(url: URL): BuildsListResponse {
  const rows = url.searchParams.get("category") === "door" ? doors : builds;
  const offset = Number(url.searchParams.get("offset") ?? 0);
  const size = Number(url.searchParams.get("page_size") ?? 20);
  const end = offset + size;
  return {
    items: rows.slice(offset, end),
    total: rows.length,
    next: end < rows.length ? { offset: end, cursor: null } : null,
    prev: offset > 0 ? { offset: Math.max(0, offset - size), cursor: null } : null,
  };
}

function recordPage(url: URL): RecordsListResponse {
  if (url.searchParams.get("page_size") === "3")
    return {
      items: records,
      total: records.length,
      next: null,
      prev: null,
      start: 0,
      pages: 1,
      multi_size_records: {},
    };
  if (url.searchParams.get("offset") === "20") {
    return {
      items: [records[1]],
      total: 2,
      next: null,
      prev: { offset: 0, cursor: null },
      start: 1,
      pages: 2,
      multi_size_records: {},
    };
  }
  return {
    items: [records[0]],
    total: 2,
    next: { offset: 20, cursor: null },
    prev: null,
    start: 0,
    pages: 2,
    multi_size_records: {},
  };
}

/** Whether the query's opening expression allows a flat 5×5 opening. */
function allowsFiveByFive(query: URLSearchParams): boolean {
  const opening = query.get("opening");
  return opening === null || ["5x5", "nxn", "nxnx1, 2<=n<=13"].includes(opening);
}

/** The fixture API's one opening expression it cannot parse. */
const BAD_OPENING = "3x3x3x3";

/**
 * The hand-picked rows of the home and records pages ask for exact tags: plain and slimeless
 * full seamless doors list the smallest 5×5 door, shared by two builds, and others nothing.
 */
function showcaseRecords(url: URL): PublicRecordSummary[] {
  const [door] = records;
  const restrictions = new Set(
    url.searchParams
      .getAll("restriction_slug")
      // The records page's opening view adds the restrictions it assumes.
      .filter((slug) => slug !== "not-locational" && slug !== "not-directional"),
  );
  const matchesTags =
    url.searchParams.getAll("pattern_slug").join() === "regular" &&
    (restrictions.size === 0 ||
      (["full-seamless", "no-slime-blocks"].every((slug) => restrictions.has(slug)) &&
        (restrictions.size === 2 ||
          (restrictions.size === 3 && restrictions.has("no-observers")))));
  if (url.searchParams.get("door_orientation") !== "Door" || !matchesTags) return [];
  return [
    {
      ...door,
      record_id: 33,
      catalogue_name: fixtureName("Smallest 5×5 seamless door"),
      criterion: "smallest",
      metrics: { volume: { value: 120, unit: "blocks", display: "120 blocks" } },
      holder_build_ids: [builds[0].id, builds[1].id],
      holders: [builds[0], builds[1]].map((build) => ({
        build_id: build.id,
        catalogue_name: build.catalogue_name,
        creators: build.creators,
        preview: build.preview,
      })),
    },
  ];
}

/**
 * The records the records page lists, before the criterion filter: doors list the 5×5
 * category, whose fastest smallest record is shared, and any size that excludes it lists
 * nothing, to show the empty state. Without a kind, doors and extenders are listed together.
 * Every fixture record is Java, so the Bedrock catalogue shows its empty state.
 */
function catalogueRecords(url: URL): PublicRecordSummary[] {
  if (url.searchParams.get("edition") === "Bedrock") return [];
  const kind = url.searchParams.get("build_kind");
  const [door, extender] = records;
  const doors: PublicRecordSummary[] = [
    {
      ...door,
      ...pick(fastestDoorRecord, ["record_id", "catalogue_name", "criterion", "metrics"]),
    },
    {
      ...door,
      holder_build_ids: [...door.holder_build_ids, builds[1].id],
      holders: [
        ...door.holders,
        {
          build_id: builds[1].id,
          catalogue_name: builds[1].catalogue_name,
          creators: builds[1].creators,
          preview: null,
        },
      ],
    },
  ];
  if (kind === null) return [...doors, extender];
  if (kind === "extender") return [extender];
  return allowsFiveByFive(url.searchParams) ? doors : [];
}

/** A grouped page of the records page's listing; the fixture has one page at most. */
function groupedRecordPage(url: URL): RecordsListResponse {
  if (url.searchParams.get("opening")?.startsWith("nxnx1, ")) {
    const items = showcaseRecords(url);
    return {
      items,
      total: items.length,
      next: null,
      prev: null,
      start: 0,
      pages: 1,
      multi_size_records: {},
    };
  }
  const criteria = url.searchParams.getAll("criterion");
  const matching = catalogueRecords(url).filter(
    (record) => criteria.length === 0 || criteria.includes(record.criterion),
  );
  const offset = Number(url.searchParams.get("offset") ?? 0);
  return {
    items: offset > 0 ? [] : matching,
    total: matching.length,
    next: null,
    prev: offset > 0 ? { offset: 0, cursor: null } : null,
    start: offset,
    pages: matching.length > 0 ? 1 : 0,
    multi_size_records: {},
  };
}

/** What the records listing with the same filters could be narrowed to. */
function recordChoices(url: URL): RecordCategoryChoices {
  if (url.searchParams.get("edition") === "Bedrock") return noChoices;
  const matching = catalogueRecords(url);
  const criteria = [...new Set(matching.map((record) => record.criterion))];
  const door = url.searchParams.get("build_kind") === "door";
  return {
    criteria,
    series_criterion: criteria.includes("smallest") ? "smallest" : (criteria[0] ?? "smallest"),
    openings: door ? ["5x5", "9x9", "nxn"] : [],
    door_orientations: door ? ["Door", "Trapdoor"] : [],
    extender_directions: [],
    extender_lengths: [],
    flights: [],
    ...(matching.length > 0 ? filterOptions : noFilterOptions),
  };
}

const noFilterOptions = { patterns: [], restrictions: [], tags: [], creators: [], attachments: [] };

/** What an empty listing could be narrowed to. */
const noChoices: RecordCategoryChoices = {
  series_criterion: "smallest",
  criteria: [],
  openings: [],
  door_orientations: [],
  extender_directions: [],
  extender_lengths: [],
  flights: [],
  ...noFilterOptions,
};

const filterOptions = {
  patterns: [
    {
      value: "regular",
      name: "Regular",
      restriction_type: null,
      pattern_group: "door_block_arrangement",
    },
    {
      value: "funnel",
      name: "Funnel",
      restriction_type: null,
      pattern_group: "door_block_arrangement",
    },
  ],
  restrictions: [{ value: "flush", name: "Flush", restriction_type: "wiring-placement" }],
  tags: [{ value: "zero-tick", name: "Zero tick", restriction_type: null }],
  creators: [
    { value: "1", name: "Alice", restriction_type: null },
    { value: "2", name: "Bob", restriction_type: null },
  ],
  attachments: ["image", "schematic"],
} satisfies Pick<RecordCategoryChoices, keyof typeof noFilterOptions>;

/** Doors list one change: Copper Bolt took the 5×5 record from the extender fixture's build. */
function holderChanges(url: URL): RecordHolderChange[] {
  if (!["door", null].includes(url.searchParams.get("build_kind"))) return [];
  const [door] = records;
  return [
    {
      record_id: door.record_id,
      catalogue_name: door.catalogue_name,
      criterion: door.criterion,
      build_kind: door.build_kind,
      edition: door.edition,
      published_at: frozenDate,
      holder_build_ids: [1],
      previous_holder_build_ids: [3],
      kind: "broken",
      metrics: door.metrics,
      previous_metrics: { opening_time: { value: 15, unit: "game_ticks", display: "15 gt" } },
      holders: door.holders,
      previous_holders: records[1].holders,
    },
  ];
}

/**
 * Browser sessions are named by their cookie value, so tests pick a state by setting it:
 * `member` has accepted the notice, `pending` and `stale` have not, and `stale` fails to
 * accept because the notice changed. Anything else is an expired session.
 */
const sessionUsers = {
  member: "Copper Fan",
  pending: "New Member",
  stale: "Slow Reader",
  moderator: "Lamp Keeper",
  admin: "Ana",
};
/** `session:subject` for each of the fixture's report groups a session has decided. */
const reportsDecided = new Set<string>();

function cookie(request: Request, name: string): string | undefined {
  // Islands reach this API cross-site in tests, where browsers withhold the site's cookies, so
  // `shareSessionWithIslands` forwards them in a header of their own.
  const jar = `${request.headers.get("Cookie") ?? ""};${request.headers.get("X-Fixture-Cookie") ?? ""}`;
  for (const pair of jar.split(";")) {
    const [key, ...value] = pair.trim().split("=");
    if (key === name) return value.join("=");
  }
  return undefined;
}

const baselineOption = {
  id: 21,
  name: "No Slime Blocks",
  opposite: "Slime Blocks",
  aliases: ["Slimeless"],
  kinds: ["door"],
};
const titleBaselines = new Map<string, number[] | null>();
const timeZones = new Map<string, string | null>();
const profileId = "00000000-0000-4000-8000-000000000007";
const hiddenProfileId = "00000000-0000-4000-8000-000000000008";
const unclaimedProfileId = "00000000-0000-4000-8000-000000000010";
const mergedProfileId = "00000000-0000-4000-8000-000000000009";
const creditId = "00000000-0000-4000-8000-000000000017";

/** A member asking to be credited for CircuitSage's unowned build. */
const creditSuggestion = (
  suggestion: Partial<CreatorSuggestionDetail> = {},
): CreatorSuggestionDetail => ({
  id: 1,
  status: "pending",
  created_at: frozenDate,
  resolved_at: null,
  undone_at: null,
  subject: "CircuitSage",
  creator: {
    id: profileId,
    name: "Space Builder",
    avatar_url: null,
    claimed: true,
    provisional: false,
    build_count: 8,
  },
  merge: null,
  display_name: null,
  handles: [],
  removed_handles: [],
  credits: [
    {
      credit_id: creditId,
      build_id: builds[1].id,
      credited_as: "CircuitSage",
      catalogue_name: builds[1].catalogue_name,
      given_name: null,
      owner: null,
    },
  ],
  approved_credit_ids: [],
  source: "",
  build_id: null,
  suggested_by: { account_id: profileId, name: "squidder" },
  resolved_by: null,
  evidence: [],
  from_link: false,
  decide_after: null,
  ...suggestion,
});

/** Sessions that have asked for CircuitSage's unowned credit. */
const suggested = new Set<string>();
/** Each session's subscription to the fixture creator. */
/** Each session's read and dismissed notifications, by ID, and whether it turned its inbox on. */
const notificationsRead = new Map<string, Set<number>>();
const notificationsDismissed = new Map<string, Set<number>>();
const inboxTurnedOn = new Set<string>();
/** Each session's favourite build IDs, newest first. */
const favourites = new Map<string, number[]>();
const savedFilters = new Map<string, SavedFilterDetail[]>();
const directMessages = new Map<string, boolean>();

/**
 * The member's inbox, newest first: Copper Bolt's new record, unread, and its acceptance,
 * read. The stale session's inbox is off and empty.
 */
function inbox(request: Request): InboxNotificationDetail[] {
  const user = cookie(request, "__Host-squid_session") ?? "";
  if (!user.startsWith("member:")) return [];
  const read = notificationsRead.get(user) ?? new Set([1]);
  const build = {
    id: 1,
    catalogue_name: fixtureName("Copper Bolt 5×5"),
    status: "approved" as const,
    given_name: null,
  };
  const items: InboxNotificationDetail[] = [
    {
      id: 2,
      revision: 1,
      created_at: "2026-11-20T12:00:00Z",
      read_at: null,
      href: "/builds/1",
      payload: {
        kind: "record_gained",
        build,
        records: [
          {
            id: 7,
            catalogue_name: fixtureName("Smallest 5×5 Piston Door"),
            historical_label: null,
          },
        ],
      },
    },
    {
      id: 1,
      revision: 1,
      created_at: "2026-11-18T09:30:00Z",
      read_at: null,
      href: "/builds/1",
      payload: { kind: "build_confirmed", build, entry: null },
    },
  ];
  const dismissed = notificationsDismissed.get(user) ?? new Set();
  return items
    .filter((item) => !dismissed.has(item.id))
    .map((item) => (read.has(item.id) ? { ...item, read_at: "2026-11-21T00:00:00Z" } : item));
}

function session(request: Request): SessionSnapshot {
  // Tests may use distinct sessions for the same role so their saved preferences stay isolated.
  const name = cookie(request, "__Host-squid_session")?.split(":")[0] ?? "";
  const display = Object.hasOwn(sessionUsers, name)
    ? sessionUsers[name as keyof typeof sessionUsers]
    : null;
  return {
    user:
      display === null
        ? null
        : {
            id: "00000000-0000-4000-8000-000000000007",
            name: display,
            avatar_url: null,
            time_zone: timeZones.get(cookie(request, "__Host-squid_session") ?? "") ?? null,
          },
    permissions:
      name === "moderator"
        ? [
            "catalogue.report.list",
            "catalogue.report.resolve",
            "build.submission.edit",
            "tag.proposal.list",
            "tag.proposal.approve",
            "tag.proposal.reject",
            "account.claim.list",
            "account.claim.approve",
            "account.claim.reject",
          ]
        : name === "admin"
          ? ACCESS_PERMISSIONS
          : [],
    counts: {
      unread_notifications: inbox(request).filter((item) => item.read_at === null).length,
      drafts: 0,
      drafts_needing_attention: 0,
      // The queues people wait on, so not sizes or tags.
      review_queue: name === "moderator" ? 7 : null,
      review_queues:
        name === "moderator"
          ? {
              submissions: 2,
              issues: 2,
              attention: 1,
              corrections: 1,
              reports: 1,
              versions: 1,
              tags: 1,
              people: 1,
              sizes: 1,
            }
          : null,
    },
    title_baseline: titleBaselines.get(cookie(request, "__Host-squid_session") ?? "")?.includes(21)
      ? baselineOption
      : null,
    default_filters: (savedFilters.get(cookie(request, "__Host-squid_session") ?? "") ?? []).filter(
      (saved) => saved.is_default,
    ),
    signed_in_at: display === null ? null : new Date().toISOString(),
  };
}

/** Browser writes need the CSRF cookie echoed in the header, as the API checks. */
function csrfMatches(request: Request): boolean {
  const token = cookie(request, "squid_csrf");
  return token !== undefined && request.headers.get("CSRF-Token") === token;
}

async function routeRequest(request: Request): Promise<Response> {
  const url = new URL(request.url);
  if (url.pathname === "/livez") return new Response("ok");
  if (url.pathname === "/v1/auth/csrf" && cookie(request, "__Host-squid_session") === "expired")
    return problem(request, 401, "UNAUTHORIZED");
  if (url.pathname === "/v1/auth/csrf") return json({ csrf_token: "fixture-csrf" });
  const signedIn =
    session(request).user === null ? null : (cookie(request, "__Host-squid_session") ?? null);
  if (
    cookie(request, "__Host-squid_session") === "expired" &&
    /^\/v1\/(?:builds\/\d+|collections)(?:\/|$)/.test(url.pathname)
  )
    return problem(request, 401, "UNAUTHORIZED");
  // Islands may only write with the CSRF token the API issued.
  if (
    request.method !== "GET" &&
    url.pathname.startsWith("/v1/submissions/drafts") &&
    !csrfMatches(request)
  )
    return problem(request, 403, "FORBIDDEN");
  const drafted = await routeDrafts(
    request,
    url,
    signedIn,
    (buildId) =>
      buildId === 1
        ? {
            display_name: null,
            description: "A seamless 5×5 piston door.",
            opening_width: 5,
            opening_height: 5,
            door_orientation: "door",
            opening_time: null,
            closing_time: null,
          }
        : null,
    detail,
  );
  if (drafted !== undefined) return drafted;
  const settings = await routeSettings(request, url, signedIn, problem);
  if (settings !== undefined) return settings;
  if (
    url.pathname.startsWith("/v1/collections") &&
    request.method !== "GET" &&
    !csrfMatches(request)
  )
    return problem(request, 403, "FORBIDDEN");
  const collected = await routeCollections(
    request,
    url,
    signedIn,
    session(request).user,
    builds,
    problem,
  );
  if (collected !== undefined) return collected;
  const polled = await routePolls(request, url, signedIn, problem);
  if (polled !== undefined) return polled;

  const stats = {
    build_count: 1,
    builds_by_year: [{ year: 2026, count: 1 }],
    records: [],
    multi_size_records: [],
    record_holders: [],
    record_builds: 0,
    collaborators: [],
  };
  // Space Builder's credits all belong to the fixture account; CircuitSage's belong to nobody.
  if (url.pathname === "/v1/credited-names/summary") {
    const name = url.searchParams.get("name")?.toLowerCase();
    const user = cookie(request, "__Host-squid_session");
    const viewer =
      session(request).user === null
        ? null
        : { pending_credit_ids: user !== undefined && suggested.has(user) ? [creditId] : [] };
    if (name === "space builder")
      return json({
        id: 9,
        name: "Space Builder",
        stats: { ...stats, collaborators: [] },
        owners: [
          { creator_id: profileId, name: "Space Builder", avatar_url: null, build_count: 1 },
        ],
        unlinked_credits: [],
        unattributed_builds: 0,
        viewer,
      });
    // Shared: the fixture account owns one build under the name, and nobody owns the other.
    if (name === "copper")
      return json({
        id: 11,
        name: "Copper",
        stats: { ...stats, build_count: 2 },
        owners: [
          { creator_id: profileId, name: "Space Builder", avatar_url: null, build_count: 1 },
        ],
        unlinked_credits: [
          {
            credit_id: "00000000-0000-4000-8000-000000000018",
            role: "creator",
            build: { id: builds[0].id, catalogue_name: builds[0].catalogue_name },
          },
        ],
        unattributed_builds: 1,
        viewer,
      });
    if (name === "miki._,0826")
      return json({
        id: 13,
        name,
        stats,
        owners: [],
        unlinked_credits: [
          {
            credit_id: "00000000-0000-4000-8000-000000000019",
            role: "creator",
            build: { id: builds[0].id, catalogue_name: builds[0].catalogue_name },
          },
        ],
        unattributed_builds: 1,
        viewer,
      });
    if (name === "circuitsage")
      return json({
        id: 7,
        name: "CircuitSage",
        stats,
        owners: [],
        unlinked_credits: [
          {
            credit_id: creditId,
            role: "creator",
            build: { id: builds[1].id, catalogue_name: builds[1].catalogue_name },
          },
        ],
        unattributed_builds: 1,
        viewer,
      });
  }
  if (url.pathname === `/v1/creators/${profileId}`) {
    const user = cookie(request, "__Host-squid_session");
    const subscription = user === undefined ? undefined : creatorFollow(user, profileId);
    return json({
      id: profileId,
      hidden: false,
      claimed: true,
      was_redirected: false,
      name: "Space Builder",
      display_name: "Space Builder",
      pronouns: "they/them",
      bio: "Flush doors and tiny extenders.",
      joined_at: "2024-03-02T10:00:00Z",
      avatar_url: null,
      handles: [
        {
          platform: "website",
          value: "https://videos.example/space",
          url: "https://videos.example/space",
          label: "Videos",
        },
        { platform: "java", value: "SpaceBuilder", verified: true },
      ],
      aliases: [
        { name: "Space Builder", build_count: 1 },
        { name: "SB", build_count: 1 },
        { name: "Copper", build_count: 1 },
      ],
      viewer:
        session(request).user === null
          ? null
          : { subscription_id: subscription ?? null, is_self: false },
    });
  }
  if (url.pathname === `/v1/creators/${unclaimedProfileId}`)
    return json({
      id: unclaimedProfileId,
      hidden: false,
      claimed: false,
      was_redirected: false,
      name: "RedFox",
      display_name: "RedFox",
      handles: [
        {
          id: 1,
          platform: "youtube",
          value: "@redfox",
          url: "https://www.youtube.com/@redfox",
        },
        { id: 2, platform: "discord", value: "redfox" },
      ],
      aliases: [{ name: "RedFox", build_count: 1 }],
      viewer: null,
    });
  if (url.pathname === `/v1/creators/${unclaimedProfileId}/handles`)
    return json([
      { id: 1, platform: "youtube", value: "@redfox", url: null, is_public: true },
      { id: 3, platform: "discord", value: "redfox_old", url: null, is_public: false },
    ]);
  if (url.pathname === `/v1/creators/${unclaimedProfileId}/stats`) return json(stats);
  if (url.pathname === `/v1/creators/${unclaimedProfileId}/history`)
    return reviewPage(url, [creditSuggestion({ status: "approved", resolved_at: frozenDate })]);
  if (url.pathname === `/v1/creators/${hiddenProfileId}`)
    return json({ id: hiddenProfileId, hidden: true });
  if (url.pathname === `/v1/creators/${mergedProfileId}`)
    return json({ id: mergedProfileId, hidden: false, canonical_id: profileId });
  if (url.pathname === `/v1/creators/${profileId}/stats`)
    return json({
      build_count: 8,
      builds_by_year: [
        { year: 2023, count: 2 },
        { year: 2024, count: 5 },
        { year: 2026, count: 1 },
      ],
      // Nine groups: more than the page shows before its "more" disclosure.
      records: Array.from({ length: 9 }, (_, index) => {
        const name = fixtureName(`Smallest ${String(index + 2)}×${String(index + 2)} door`);
        return {
          name,
          criterion: "smallest" as const,
          edition: records[0].edition,
          holdings: [
            {
              record_id: records[0].record_id + index,
              catalogue_name: name,
              unrestricted_name: name,
              category_name: name,
              criterion: "smallest" as const,
              edition: records[0].edition,
              all_time: true,
              headline: true,
              build_id: builds[0].id,
            },
          ],
        };
      }),
      multi_size_records: [],
      record_holders: [
        {
          build_id: builds[0].id,
          catalogue_name: builds[0].catalogue_name,
          creators: builds[0].creators,
          preview: builds[0].preview,
        },
      ],
      record_builds: 3,
      collaborators: [
        { name: "CircuitSage", creator_id: null, shared_builds: 3 },
        {
          name: "Copper Fan",
          creator_id: "00000000-0000-4000-8000-000000000010",
          shared_builds: 1,
        },
      ],
    });
  if (url.pathname.startsWith("/v1/accounts/me/notifications/inbox")) {
    const user = cookie(request, "__Host-squid_session");
    if (user === undefined || session(request).user === null)
      return problem(request, 401, "AUTHENTICATION_REQUIRED");
    const items = inbox(request);
    if (request.method === "GET") {
      const unreadOnly = url.searchParams.get("unread_only") === "true";
      const listed = items.filter((item) => !unreadOnly || item.read_at === null);
      const size = Number(url.searchParams.get("page_size") ?? 20);
      return json({
        items: listed.slice(0, size),
        total: listed.length,
        next: null,
        prev: null,
        unread_count: items.filter((item) => item.read_at === null).length,
      });
    }
    if (!csrfMatches(request)) return problem(request, 403, "FORBIDDEN");
    if (request.method === "DELETE") {
      const id = Number(/\/inbox\/(\d+)$/.exec(url.pathname)?.[1]);
      notificationsDismissed.set(user, new Set(notificationsDismissed.get(user)).add(id));
      return new Response(null, { status: 204 });
    }
    const read = new Set(notificationsRead.get(user) ?? [1]);
    const [, id, action] = /\/inbox\/(?:(\d+)\/)?(read|unread|read-all)$/.exec(url.pathname) ?? [];
    if (action === "read-all") {
      const through = Number(url.searchParams.get("through_id") ?? Infinity);
      for (const item of items) if (item.id <= through) read.add(item.id);
    } else if (action === "read") read.add(Number(id));
    else if (action === "unread") read.delete(Number(id));
    else return problem(request, 404, "NOT_FOUND");
    notificationsRead.set(user, read);
    return new Response(null, { status: 204 });
  }
  if (url.pathname === "/v1/accounts/me/notifications/preferences") {
    const user = cookie(request, "__Host-squid_session") ?? "";
    if (request.method === "PATCH") {
      if (!csrfMatches(request)) return problem(request, 403, "FORBIDDEN");
      const body = (await request.json()) as { web_enabled?: boolean; dm_enabled?: boolean };
      if (body.web_enabled === true) inboxTurnedOn.add(user);
      if (body.dm_enabled !== undefined) directMessages.set(user, body.dm_enabled);
    }
    return json({
      revision: 1,
      web_enabled: !user.startsWith("stale:") || inboxTurnedOn.has(user),
      dm_enabled: directMessages.get(user) ?? false,
      dm_suspended: false,
    });
  }
  if (
    ["/v1/records", "/v1/records/choices", "/v1/builds"].includes(url.pathname) &&
    url.searchParams.get("opening") === BAD_OPENING
  )
    return problem(request, 400, "INVALID_QUERY", "opening");
  // Copper's build that no public profile owns.
  if (
    url.pathname === "/v1/builds" &&
    (url.searchParams.get("creator_name_id") === "13" ||
      (url.searchParams.get("creator_name_id") === "11" &&
        url.searchParams.get("unattributed") === "true"))
  )
    return json({ items: [builds[0]], total: 1, prev: null, next: null });
  if (
    url.pathname === "/v1/builds" &&
    (url.searchParams.has("creator_name_id") || url.searchParams.has("creator_id"))
  )
    return json({
      items: [
        {
          ...builds[1],
          creators: [{ name: "Space Builder", creator_id: profileId }],
          credits: [
            {
              credit_id: creditId,
              name_id: 7,
              name: "Space Builder",
              role: "creator",
              kind: "name",
              creator_id: profileId,
              attribution: "explicit",
              username: null,
            },
          ],
        },
      ],
      total: 1,
      prev: null,
      next: null,
    });
  const submissionId = "babfbdfd-c205-469d-ba81-ae5228ea79ca";
  const submitted = {
    id: submissionId,
    build_id: 77,
    title: "Piston relay",
    kind: "new_build",
    status: "rejected",
    submitted_at: frozenDate,
    published: false,
    decided_revision: 2,
  };
  if (url.pathname === "/v1/submissions/drafts/active/status") {
    if (request.headers.get("If-None-Match") === '"pending"')
      return new Response(null, { status: 304, headers: { ETag: '"pending"' } });
    const response = json({
      draft_id: "active",
      draft_revision: 2,
      status: "pending",
      attempt_number: 1,
      issues: [],
      build_id: null,
    });
    response.headers.set("ETag", '"pending"');
    return response;
  }
  if (url.pathname === "/v1/submissions") {
    const statuses = url.searchParams.has("history")
      ? [url.searchParams.get("history") === "true" ? "rejected" : "pending"]
      : url.searchParams.getAll("status");
    const items = [
      submitted,
      {
        ...submitted,
        id: "00000000-0000-4000-8000-000000000041",
        title: "Slime clock",
        status: "pending",
      },
    ].filter((item) => statuses.length === 0 || statuses.includes(item.status));
    return json({ items, total: items.length, prev: null, next: null });
  }
  if (url.pathname === `/v1/submissions/${submissionId}/record-preview`)
    return json({
      revision: 1,
      evaluated_at: frozenDate,
      missing_fields: [],
      records: [
        {
          record_id: null,
          edition: "Java",
          catalogue_name: fixtureName("First 2×2 door"),
          criterion: "first",
          scope: "all_time",
          version_id: null,
          outcome: "undecided",
          missing: [{ fact: "completion_at", fields: ["completion"], build_id: null }],
          current_holders: [],
        },
      ],
    });
  if (url.pathname === `/v1/submissions/${submissionId}`)
    return json({
      submission: submitted,
      base_revision: null,
      vote_session_id: null,
      facts: { description: "A submitted relay" },
      reviewed_facts: {},
      review_revision: null,
      can_approve: false,
      can_reject: false,
    });
  if (url.pathname.startsWith("/v1/accounts/me/saved-filters")) {
    if (signedIn === null) return problem(request, 401, "AUTHENTICATION_REQUIRED");
    const saved = savedFilters.get(signedIn) ?? [];
    if (request.method === "GET") return json(saved);
    if (!csrfMatches(request)) return problem(request, 403, "FORBIDDEN");
    const id = url.pathname.split("/")[5];
    const rest = saved.filter((filter) => filter.id !== id);
    if (request.method === "DELETE") {
      savedFilters.set(signedIn, rest);
      return new Response(null, { status: 204 });
    }
    const body = (await request.json()) as Omit<SavedFilterDetail, "id">;
    const next = {
      id: crypto.randomUUID(),
      ...saved.find((filter) => filter.id === id),
      ...body,
    };
    savedFilters.set(signedIn, [...rest, next]);
    return json(next, request.method === "POST" ? 201 : 200);
  }
  if (url.pathname.startsWith("/v1/accounts/me/favourites")) {
    if (signedIn === null) return problem(request, 401, "AUTHENTICATION_REQUIRED");
    const saved = favourites.get(signedIn) ?? [];
    if (url.pathname === "/v1/accounts/me/favourites/matching") {
      const asked = new Set(url.searchParams.getAll("build_ids").map(Number));
      return json(saved.filter((id) => asked.has(id)));
    }
    if (url.pathname === "/v1/accounts/me/favourites") {
      const items = saved.flatMap((id) => builds.filter((build) => build.id === id));
      return json({ items, total: items.length, next: null, prev: null });
    }
    if (!csrfMatches(request)) return problem(request, 403, "FORBIDDEN");
    const id = Number(url.pathname.split("/").at(-1));
    const rest = saved.filter((other) => other !== id);
    favourites.set(signedIn, request.method === "DELETE" ? rest : [id, ...rest]);
    return new Response(null, { status: 204 });
  }
  if (url.pathname === "/v1/accounts/me/builds")
    return json({
      items: [
        {
          build_id: 1,
          catalogue_name: fixtureName("Copper Bolt"),
          given_name: null,
          roles: ["creator"],
        },
        {
          build_id: 2,
          catalogue_name: fixtureName("Seamless 3×3 piston door"),
          given_name: null,
          roles: ["designer", "layout"],
        },
        {
          build_id: 3,
          catalogue_name: fixtureName("Iris trapdoor"),
          given_name: null,
          roles: [],
        },
      ],
      total: 3,
      prev: null,
      next: null,
    });
  if (url.pathname === "/v1/accounts/me/credited-names") return json([]);
  if (url.pathname === "/v1/accounts/me/merge-suggestions") return json([]);
  if (url.pathname === "/v1/accounts/me/suggestions") {
    const id = url.searchParams.get("suggestion_id");
    const rows =
      url.searchParams.get("history") === "true"
        ? [
            creditSuggestion({
              id: 7,
              status: "approved",
              created_at: new Date(Date.parse(frozenDate) - 86_400_000).toISOString(),
              resolved_at: frozenDate,
              approved_credit_ids: [creditId],
            }),
          ].filter((row) => id === null || Number(id) === row.id)
        : suggested.has(cookie(request, "__Host-squid_session") ?? "")
          ? [creditSuggestion()]
          : [];
    return reviewPage(url, rows);
  }
  if (
    url.pathname === "/v1/creators/suggestions" &&
    request.method === "POST" &&
    csrfMatches(request)
  ) {
    const user = cookie(request, "__Host-squid_session");
    if (user !== undefined && !suggested.has(user)) {
      suggested.add(user);
      return json(creditSuggestion(), 201);
    }
    return problem(request, 422, "VALIDATION_ERROR");
  }
  if (url.pathname === "/v1/settings/time-zone" && request.method === "POST") {
    const user = cookie(request, "__Host-squid_session");
    if (user === undefined || session(request).user === null)
      return problem(request, 401, "AUTHENTICATION_REQUIRED");
    if (!csrfMatches(request)) return problem(request, 403, "FORBIDDEN");
    const { time_zone } = (await request.json()) as { time_zone: string | null };
    timeZones.set(user, time_zone);
    return json({ time_zone }, 201);
  }
  if (url.pathname === "/v1/title-baseline") {
    const user = cookie(request, "__Host-squid_session");
    if (request.method === "POST") {
      if (user === undefined || session(request).user === null)
        return problem(request, 401, "AUTHENTICATION_REQUIRED");
      if (!csrfMatches(request)) return problem(request, 403, "FORBIDDEN");
      const { selection } = (await request.json()) as { selection: number[] | null };
      titleBaselines.set(user, selection);
      return json({ selection }, 201);
    }
    return json({
      options: [baselineOption],
      default: [],
      selection: (user === undefined ? undefined : titleBaselines.get(user)) ?? null,
    });
  }
  if (url.pathname === "/v1/session" && cookie(request, "__Host-squid_session") === "outage")
    return problem(request, 503, "SERVICE_UNAVAILABLE");
  if (url.pathname === "/v1/records/429") {
    const response = problem(request, 429, "RATE_LIMITED");
    response.headers.set("Retry-After", "45");
    return response;
  }
  if (url.pathname === "/v1/session") return json(session(request));
  if (url.pathname === "/v1/auth/providers") {
    return json([{ id: "discord" }] satisfies BrowserProvider[]);
  }
  if (url.pathname === "/v1/privacy/policy") {
    return json({
      version: "2026-08-18",
      locale: "en",
      title: "Privacy notice",
      body: "Redstone Squid stores your Discord user ID.\n\nAutomatic indexing is off by default.",
    } satisfies PrivacyNoticeDetail);
  }
  if (url.pathname === "/v1/auth/logout" && request.method === "POST") {
    if (!csrfMatches(request)) return problem(request, 403, "FORBIDDEN");
    return new Response(null, { status: 204 });
  }

  const access = await routeAccess(
    request,
    url,
    session(request).permissions.includes("perm.subject.inspect")
      ? cookie(request, "__Host-squid_session")
      : undefined,
    problem,
  );
  if (access !== null) return access;
  const tagged = routeTags(request, url, problem);
  if (tagged !== undefined) return tagged;

  if (url.pathname === "/v1/builds") return json(buildPage(url) satisfies BuildsListResponse);
  if (url.pathname === "/v1/versions")
    return json({
      items: [{ id: 1, edition: "Java", major: 1, minor: 21, patch: 0, display_name: "Java 1.21" }],
      total: 1,
      next: null,
      prev: null,
    });
  if (url.pathname === "/v1/builds/choices") {
    return json({
      extender_directions: ["Horizontal", "Upward"],
      extender_lengths: [2, 3, 4, 6, 12],
      flights: ["Horizontal", "2-way Horizontal", "Upward", "Diagonal"],
      patterns: filterOptions.patterns.map((option, index) => ({ ...option, builds: 40 - index })),
      restrictions: filterOptions.restrictions.map((option, index) => ({
        ...option,
        builds: 40 - index,
      })),
      tags: filterOptions.tags.map((option, index) => ({ ...option, builds: 40 - index })),
      door_orientations: ["Door", "Trapdoor"],
      attachments: filterOptions.attachments,
      creators: filterOptions.creators.filter(({ value }) =>
        url.searchParams.getAll("creator_name_id").includes(value),
      ),
      has_creators: true,
    } satisfies BuildsChoicesResponse);
  }
  if (url.pathname === "/v1/builds/creators")
    return json(filterOptions.creators satisfies BuildsCreatorsResponse);
  if (url.pathname === "/v1/builds/openings")
    return json([
      { expression: "5x5", builds: 1 },
      { expression: "nxn", builds: 1 },
    ] satisfies BuildsOpeningsResponse);
  // Both detail reads exceed the catalogue client's five-second deadline.
  if (url.pathname === "/v1/builds/998") {
    await new Promise((resolve) => setTimeout(resolve, 5_500));
    return json(detail);
  }
  if (url.pathname === "/v1/builds/998/schematics") {
    await new Promise((resolve) => setTimeout(resolve, 5_500));
    return json({
      items: [],
      total: 0,
      next: null,
      prev: null,
    } satisfies BuildSchematicsListResponse);
  }
  // Moderators read every queue, each holding one item; members may only submit reports.
  if (url.pathname === "/v1/review-queues" && session(request).user !== null) {
    const reads = session(request).permissions.includes("catalogue.report.list");
    return json([
      ...(reads
        ? ["submissions", "attention", "corrections", "versions", "tags", "people"].map((key) => ({
            key,
            pending_path: `/v1/${key}`,
            history_path: key === "attention" ? null : `/v1/review-queues/${key}/history`,
            submit_path: null,
          }))
        : []),
      {
        key: "reports",
        history_path: reads ? "/v1/review-queues/reports/history" : null,
        pending_path: reads ? "/v1/review-queues/reports" : null,
        submit_path: "/v1/review-queues/reports",
      },
    ] satisfies QueueLinks[]);
  }
  const reviewQueue = reviewQueueItem(request, url);
  if (reviewQueue !== undefined) return reviewQueue;
  if (url.pathname.startsWith("/v1/review-queues/reports") && session(request).user !== null) {
    const user = cookie(request, "__Host-squid_session") ?? "";
    if (url.pathname === "/v1/review-queues/reports" && request.method === "GET")
      return reviewPage(
        url,
        (
          [
            {
              build: detail,
              record: null,
              kind: "invalid",
              reports: [
                {
                  id: 1,
                  kind: "invalid",
                  category: null,
                  note: "Just a meme",
                  created_at: "2026-12-01T00:00:00Z",
                  reporter: "squidder",
                },
              ],
            },
            {
              build: null,
              record: {
                record_id: 11,
                catalogue_name: records[0].catalogue_name,
                edition: "Java",
                holder_builds: [detail],
              },
              kind: "better_build",
              reports: [
                {
                  id: 2,
                  kind: "better_build",
                  category: null,
                  note: "A 4-tick version on my server",
                  created_at: "2026-12-02T00:00:00Z",
                  reporter: "squidder",
                },
              ],
            },
          ] satisfies ReportGroupView[]
        ).filter(({ build }) => !reportsDecided.has(`${user}:${build ? "build" : "record"}`)),
      );
    if (
      request.method === "POST" &&
      url.pathname === "/v1/review-queues/reports/builds/1/take-down"
    ) {
      if (!csrfMatches(request)) return problem(request, 403, "FORBIDDEN");
      reportsDecided.add(`${user}:build`);
      return new Response(null, { status: 204 });
    }
    if (
      request.method === "POST" &&
      url.pathname === "/v1/review-queues/reports/records/11/resolve"
    ) {
      if (!csrfMatches(request)) return problem(request, 403, "FORBIDDEN");
      reportsDecided.add(`${user}:record`);
      return new Response(null, { status: 204 });
    }
  }
  if (/^\/v1\/builds\/\d+\/version-results$/.test(url.pathname))
    return json({
      pending:
        url.pathname === "/v1/builds/1/version-results"
          ? [{ build_id: 1, version: "Java 1.21.4", works: 0, fails: 2 }]
          : [],
      can_decide: false,
    } satisfies VersionResults);
  if (
    request.method === "POST" &&
    [
      "/v1/builds/1/compatibility-reports",
      "/v1/review-queues/reports",
      "/v1/review-queues/reports/records/11",
    ].includes(url.pathname)
  ) {
    if (session(request).user === null) return problem(request, 401, "AUTHENTICATION_REQUIRED");
    if (!csrfMatches(request)) return problem(request, 403, "FORBIDDEN");
    const body = (await request.json()) as Partial<ReportInput & CompatibilityReportRequest>;
    if (url.pathname.endsWith("/compatibility-reports"))
      return json({ counted: false } satisfies CompatibilityReportResult);
    // As the API does, a wrong-category report must say where the build belongs.
    if ((body.kind === "wrong_category") !== (body.category != null))
      return problem(request, 422, "VALIDATION_ERROR");
    return json(1);
  }
  const summary = /^\/v1\/(builds|records)\/(\d+)\/summary$/.exec(url.pathname);
  if (summary) {
    const id = Number(summary[2]);
    const found =
      summary[1] === "builds"
        ? (builds.find((build) => build.id === id) ?? doors.find((build) => build.id === id))
        : records.find((record) => record.record_id === id);
    return found === undefined ? problem(request, 404, "not_found") : json(found);
  }
  if (/^\/v1\/builds\/\d+\/similar$/.test(url.pathname)) return json(builds.slice(0, 5));
  const door = doors.find((row) => url.pathname === `/v1/builds/${row.id}`);
  if (door)
    return json({
      ...detail,
      ...door,
      // Signed-in visitors may propose an edit, as members can.
      viewer:
        session(request).user === null
          ? null
          : {
              edit_mode: "propose",
              can_edit: false,
              can_change_category: false,
              can_merge: false,
              take_down_reasons: [],
              can_review: false,
              can_download_private_schematics: false,
              can_measure_timing: false,
              followed_account_subscription_ids: {},
              ballot: null,
            },
    } satisfies BuildDetail);
  if (url.pathname === "/v1/builds/2") return json(schematicDetail);
  // A 3 high door that grows from 2 wide.
  if (url.pathname === `/v1/builds/${EXPANDABLE_BUILD_ID}`) {
    const [holder] = openingRecord(5, 50).holders;
    return json({ ...detail, ...holder, id: EXPANDABLE_BUILD_ID } satisfies BuildDetail);
  }
  if (url.pathname === `/v1/builds/${EXPANDABLE_BUILD_ID}/opening`) {
    const [width = 5, height = 3, depth = 1] = (url.searchParams.get("opening") ?? "5x3x1")
      .split("x")
      .map(Number);
    const opening: [number, number, number] = [width, height, depth];
    return json(
      (width >= 2 && height === 3 && depth === 1
        ? { opening, at: { opening, supported: true, volume: 10 * width, opening_time: 12 } }
        : { opening, at: null, nearest: [[Math.max(width, 2), 3, 1]] }) satisfies OpeningCheck,
    );
  }
  if (url.pathname === "/v1/builds/3") return json({ ...detail, ...builds[2] });
  if (url.pathname === "/v1/builds/1/schematics/sharing") return json([]);
  if (url.pathname === "/v1/builds/1/schematics") {
    return json({
      items: [schematic],
      total: 1,
      next: null,
      prev: null,
    } satisfies BuildSchematicsListResponse);
  }
  if (/^\/v1\/builds\/\d+(?:\/schematics)?$/.test(url.pathname))
    return problem(request, 404, "not_found");

  if (url.pathname === "/v1/records")
    return json(
      url.searchParams.has("group_by") || url.searchParams.has("restriction_match")
        ? groupedRecordPage(url)
        : recordPage(url),
    );
  if (url.pathname === "/v1/records/openings") {
    if (request.method === "POST") return json({ record_id: SAVED_OPENING_ID });
    return json(
      ({
        "7x3": { items: [openingRecord(7, 70)] },
        "5x5": { items: [openingRecord(5, 50, 5)] },
      }[url.searchParams.get("opening") ?? ""] ?? {
        no_holder: "unknown_limits",
      }) satisfies OpeningRecords,
    );
  }
  if (url.pathname === "/v1/records/openings/sizes") {
    const [, , depth = 1] = (url.searchParams.get("opening") ?? "").split("x").map(Number);
    return json({ sizes: openingSizes(depth) } satisfies OpeningSizes);
  }
  if (url.pathname === "/v1/records/openings/record") {
    const user = cookie(request, "__Host-squid_session");
    const follow = user === undefined ? undefined : recordFollow(user, SAVED_OPENING_ID);
    return json({
      ...openingRecord(7, 70),
      record_id: follow === undefined ? null : SAVED_OPENING_ID,
      runners_up: [builds[1]],
      multi_size_records: [
        {
          record_id: 5,
          catalogue_name: multiSizeRecord.catalogue_name,
          edition: multiSizeRecord.edition,
          span: multiSizeRecord.span,
        },
      ],
      tag_links: recordDetail.tag_links,
      viewer: user === undefined ? null : { subscription_id: follow ?? null },
    } satisfies OpeningRecordDetail);
  }
  if (url.pathname === "/v1/records/choices") return json(recordChoices(url));
  if (url.pathname === "/v1/records/versions" || url.pathname === "/v1/records/overview") {
    const java1216 = { version_id: 6, major: 1, minor: 21, patch: 6 };
    const editions = [
      {
        edition: "Java",
        searchable_scopes: ["all_time", "up_to_date", "1.21.7", "example-server", "1.21.6"],
        aliases: [
          { key: "up_to_date", release: { version_id: 7, major: 1, minor: 21, patch: 7 } },
          { key: "example-server", release: java1216 },
        ],
        releases: [java1216, { version_id: 5, major: 1, minor: 21, patch: 5 }],
      },
      { edition: "Bedrock", aliases: [], releases: [], searchable_scopes: ["all_time"] },
    ] satisfies RecordEditionReleases[];
    if (url.pathname === "/v1/records/versions") return json(editions);
    const rows = [
      [],
      ["full-seamless", "no-slime-blocks"],
      ["full-seamless", "no-slime-blocks", "no-observers"],
    ].map((extra) => {
      const restrictions = ["not-locational", "not-directional", ...extra];
      const listing = new URL(url);
      listing.searchParams.set("door_orientation", "Door");
      listing.searchParams.set("pattern_slug", "regular");
      for (const slug of restrictions) listing.searchParams.append("restriction_slug", slug);
      return { orientation: "Door", restrictions, records: showcaseRecords(listing) };
    });
    return json({ editions, rows });
  }
  if (url.pathname === "/v1/records/changes") return json(holderChanges(url));
  if (url.pathname === `/v1/records/${recordDetail.record_id}`)
    return json(recordDetail satisfies RecordView);
  if (url.pathname === `/v1/records/${expandableRecord.record_id}`) return json(expandableRecord);
  if (url.pathname === `/v1/records/${fastestDoorRecord.record_id}`) return json(fastestDoorRecord);
  if (url.pathname === `/v1/records/spans/${multiSizeRecord.record_id}`)
    return json(multiSizeRecord);
  if (/^\/v1\/records\/(?:spans\/)?\d+$/.test(url.pathname))
    return problem(request, 404, "not_found");

  if (url.pathname === "/v1/search/suggest") {
    return json({
      suggestions: ["door", "door type", "door seamless"],
    } satisfies SearchSuggestions);
  }
  if (url.pathname === "/v1/suggest/creator_profiles") {
    const query = (url.searchParams.get("q") ?? "").toLowerCase();
    return json({
      source: "creator_profiles",
      revision: null,
      replacement: null,
      items: ["CircuitSage"]
        .filter((name) => name.toLowerCase().includes(query))
        .map((label) => ({ value: profileId, label, description: null, kind: "creator" })),
    } satisfies SuggestionPage);
  }
  if (url.pathname === "/v1/suggest/build_titles") {
    const query = (url.searchParams.get("q") ?? "").toLowerCase();
    return json({
      source: "build_titles",
      revision: null,
      replacement: null,
      items: ["door", "door type", "door seamless"]
        .filter((value) => value.startsWith(query))
        .map((value) => ({ value, label: value, description: null, kind: "text" })),
    } satisfies SuggestionPage);
  }
  if (url.pathname === "/v1/search") {
    const query = url.searchParams.get("q") ?? "";
    if (query.includes("syntax:error") || query === "(")
      return problem(request, 400, "INVALID_QUERY", "q");
    if (query === "no such door") {
      const empty: SearchPage = {
        normalized_query: query,
        expression: null,
        items: [],
        total: 0,
        total_is_bounded: false,
        next: null,
        prev: null,
        filters: [],
        counts: null,
      };
      return json(empty);
    }
    const build = builds[0];
    const page: SearchPage = {
      title_baseline: session(request).title_baseline,
      normalized_query: query,
      expression: null,
      items: [
        { resource_kind: "build", score: 1, build },
        {
          resource_kind: "record",
          score: 0.8,
          record: {
            record_id: records[0].record_id,
            catalogue_name: records[0].catalogue_name,
            edition: records[0].edition,
            build_id: 1,
            criterion: records[0].criterion,
            release: null,
            metrics: { opening_time: { value: 8, unit: "game_ticks", display: "8 gt" } },
          },
        },
        {
          resource_kind: "span",
          score: 0.7,
          span: {
            ...pick(multiSizeRecord, ["record_id", "catalogue_name", "edition", "span"]),
            release: multiSizeRecord.release ?? null,
            opening: null,
            ranges: multiSizeRecord.openings.regions.map(({ region, volume }) => ({
              region,
              holders: [],
              volume,
            })),
            remaining_ranges: 2,
            variants: ["Not Locational", "Not Directional", "Observerless"].map(
              (restriction, index) => ({
                record_id: multiSizeRecord.record_id + index + 1,
                catalogue_name: {
                  formal: {
                    first_line: multiSizeRecord.catalogue_name.formal.first_line,
                    second_line: restriction,
                  },
                  inline: `${multiSizeRecord.catalogue_name.inline} (${restriction})`,
                },
                release: null,
              }),
            ),
            more_variants: true,
          },
        },
        {
          resource_kind: "metadata",
          score: 0.5,
          metadata: {
            id: "tag:1",
            title: "Seamless",
            metadata_kind: "tag",
            slug: "seamless",
            description: "A seamless opening.",
            aliases: ["full seamless"],
          },
        },
      ],
      total: 4,
      total_is_bounded: false,
      next: null,
      prev: null,
      filters: [],
      counts:
        url.searchParams.get("counts") === "true"
          ? { all: 4, builds: 1, records: 2, metadata: 1 }
          : null,
    };
    if (url.searchParams.get("scope") === "builds") {
      page.items = page.items.filter((item) => item.resource_kind === "build");
      page.total = page.items.length;
    }
    return json(page);
  }
  return problem(request, 404, "not_found");
}

async function handleIncoming(incoming: IncomingMessage, outgoing: ServerResponse): Promise<void> {
  try {
    const headers = new Headers();
    for (const [name, value] of Object.entries(incoming.headers)) {
      if (Array.isArray(value)) value.forEach((item) => headers.append(name, item));
      else if (value !== undefined) headers.set(name, value);
    }
    const request = new Request(`http://127.0.0.1:${port}${incoming.url ?? "/"}`, {
      method: incoming.method,
      headers,
      body:
        incoming.method === "GET" || incoming.method === "HEAD"
          ? undefined
          : await readText(incoming),
    });
    // The site's islands call the API from another loopback origin, as in development, so
    // their writes are preflighted.
    const origin = incoming.headers.origin;
    const response =
      incoming.method === "OPTIONS"
        ? new Response(null, {
            status: 204,
            headers: {
              "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE",
              "Access-Control-Allow-Headers":
                incoming.headers["access-control-request-headers"] ?? "Content-Type",
            },
          })
        : await routeRequest(request);
    if (origin !== undefined) {
      response.headers.set("Access-Control-Allow-Origin", origin);
      response.headers.set("Access-Control-Allow-Credentials", "true");
      // As the API does, so islands can send the ETag back as If-Match.
      response.headers.set("Access-Control-Expose-Headers", "ETag");
    }
    outgoing.statusCode = response.status;
    response.headers.forEach((value, name) => outgoing.setHeader(name, value));
    outgoing.end(Buffer.from(await response.arrayBuffer()));
  } catch (error) {
    outgoing.statusCode = 500;
    outgoing.end("fixture server error");
    console.error(
      JSON.stringify({
        event: "fixture_api_error",
        error: error instanceof Error ? error.message : String(error),
      }),
    );
  }
}

const server = createServer((incoming, outgoing) => {
  void handleIncoming(incoming, outgoing);
});
server.listen(port, process.env.FIXTURE_API_HOST ?? "0.0.0.0");

console.info(JSON.stringify({ event: "fixture_api_started", port, frozen_date: frozenDate }));

function reviewPage(url: URL, items: unknown[]) {
  const offset = Number(url.searchParams.get("offset") ?? 0);
  const size = Number(url.searchParams.get("page_size") ?? 20);
  return json({
    items: items.slice(offset, offset + size),
    total: items.length,
    prev: offset > 0 ? { offset: Math.max(offset - size, 0) } : null,
    next: offset + size < items.length ? { offset: offset + size } : null,
  });
}

/** Two builds from one post, with two files nobody sorted and a question about the second. */
function catalogueIssue(id: number) {
  return {
    category: "door",
    id,
    revision: builds[id - 1]?.revision ?? 1,
    title: detail.catalogue_name.inline,
    description: null,
    credits: ["CircuitSage"],
    timings: {},
    position: id,
    width: 9,
    height: 7,
    depth: 4,
    reported: null,
    calculated: 252,
    conflict: false,
    notes: id === 2 ? ["The post says 0.4 s to close, but its reply says 0.6 s."] : [],
    questions:
      id === 2
        ? [
            {
              question: "Decide whether the floor counts towards the volume.",
              excerpt: "40 blocks excluding floor; 50 including floor.",
            },
          ]
        : [],
    sources: [
      {
        link: "https://discord.com/channels/1/2/3",
        content: "in order:\nsmallest 5x5 door\nsame door, hidden input",
      },
    ],
    attachments: ["first", "second"].map((identity) => ({
      identity,
      filename: `${identity}.png`,
      detail: "",
      mime: "image/png",
      state: "ready" as const,
    })),
    images: [],
    videos: [],
  } satisfies CatalogueIssue;
}

function queuedSubmission(
  id: string,
  kind: "new_build" | "edit",
  reason: "vote" | "reply",
  submitted_at: string,
) {
  return {
    id,
    subject: "submission",
    subject_id: id,
    description: kind,
    build: detail,
    submission: {
      reason,
      submission: {
        id,
        build_id: 1,
        title: detail.catalogue_name.inline,
        kind,
        status: "pending",
        submitted_at,
        published: kind === "edit",
        decided_revision: null,
      },
    },
  } satisfies ReviewItem;
}

/** One waiting item in each staff queue other than reports, for the moderator. */
function reviewQueueItem(request: Request, url: URL): Response | undefined {
  if (!session(request).permissions.includes("catalogue.report.list")) return undefined;
  const page = (items: unknown[]) => reviewPage(url, items);
  const actor = { name: "squidder", account_id: "00000000-0000-4000-8000-000000000011" };
  const week = new Date(Date.now() - 7 * 86_400_000).toISOString();
  if (request.method === "POST" && url.pathname.endsWith("000031/decision"))
    return csrfMatches(request) ? json({}) : problem(request, 403, "FORBIDDEN");
  if (
    request.method === "POST" &&
    url.pathname === "/v1/submissions/revisions/00000000-0000-4000-8000-000000000041/approve"
  )
    return csrfMatches(request) ? json({}) : problem(request, 403, "FORBIDDEN");
  if (request.method === "PATCH" && url.pathname === "/v1/builds/1")
    return csrfMatches(request)
      ? json({ ...detail, revision: detail.revision + 1 })
      : problem(request, 403, "FORBIDDEN");
  if (request.method === "POST" && url.pathname.startsWith("/v1/tags/review/"))
    return csrfMatches(request)
      ? json({ changed: [1], failed: [] } satisfies MappingResponse)
      : problem(request, 403, "FORBIDDEN");
  const issue = /^\/v1\/review-queues\/catalogue-issues\/(\d+)$/.exec(url.pathname)?.[1];
  if (issue !== undefined) return json(catalogueIssue(Number(issue)));
  if (url.pathname.startsWith("/v1/review-queues/catalogue-issues/"))
    return new Response(readFileSync("public/fixtures/copper-door.svg"), {
      headers: { "Content-Type": "image/svg+xml" },
    });
  if (request.method === "POST" && url.pathname === "/v1/review-queues/catalogue/split")
    return csrfMatches(request)
      ? json({ draft_id: "00000000-0000-4000-8000-000000000077" } satisfies SplitDraft)
      : problem(request, 403, "FORBIDDEN");
  if (request.method === "POST" && url.pathname === "/v1/review-queues/catalogue/save")
    return csrfMatches(request)
      ? json({ receipt: "00000000-0000-4000-8000-000000000071" })
      : problem(request, 403, "FORBIDDEN");
  switch (url.pathname) {
    case "/v1/review-queues/people/history": {
      return page([
        {
          id: 7,
          outcome: "approved",
          subject: "CircuitSage",
          participant: "squidder",
          reviewer: actor,
          occurred_at: week,
          accepted: [1],
          declined: [2],
        },
      ]);
    }
    case "/v1/review-queues/tags/history":
    case "/v1/review-queues/versions/history":
    case "/v1/review-queues/reports/history":
    case "/v1/review-queues/issues/history": {
      return page([]);
    }
    case "/v1/submissions/00000000-0000-4000-8000-000000000031": {
      return json({
        submission: {
          id: "00000000-0000-4000-8000-000000000031",
          build_id: 1,
          title: detail.catalogue_name.inline,
          kind: "new_build",
          status: "pending",
          submitted_at: week,
          published: false,
          decided_revision: null,
        },
        base_revision: null,
        vote_session_id: 31,
        facts: {},
        review_revision: detail.revision,
        reviewed_facts: {},
        can_approve: true,
        can_reject: true,
        build: {
          ...detail,
          status: "pending",
          viewer: {
            edit_mode: "direct",
            can_edit: true,
            can_change_category: true,
            can_merge: true,
            take_down_reasons: ["details", "rules", "other"],
            can_review: true,
            can_download_private_schematics: true,
            can_measure_timing: true,
            followed_account_subscription_ids: {},
            ballot: null,
          },
        },
        reasons: [
          { code: "missing_evidence", uses: ["reject", "request_changes"], fields: false },
          { code: "details", uses: ["reject", "request_changes"], fields: false },
          { code: "rules", uses: ["reject", "take_down"], fields: false },
          { code: "other", uses: ["reject", "request_changes", "take_down"], fields: false },
        ],
        conversation: {
          awaiting: "staff",
          notes: true,
          as_staff: true,
          versions: [
            {
              number: 1,
              created_at: week,
              author: { name: "Builder", account_id: "fixture-builder" },
              since: [
                { field: "dimensions", before: [9, 7, 5], after: [9, 7, 4] },
                { field: "media", before: null, after: null },
              ],
            },
            {
              number: 2,
              created_at: week,
              author: { name: "Moderator", account_id: "fixture-moderator" },
              since: [],
            },
          ],
          entries: [
            {
              id: 1,
              kind: "note",
              created_at: week,
              author: { name: "Moderator", account_id: "fixture-moderator" },
              from_staff: true,
              signed_as_staff: false,
              event: null,
              body: "The video shows one block less.",
              reasons: [],
              revision: null,
              field: "capture_width",
              version: 1,
            },
            {
              id: 2,
              kind: "event",
              created_at: week,
              author: { name: "Moderator", account_id: "fixture-moderator" },
              from_staff: true,
              signed_as_staff: false,
              event: "edited",
              body: null,
              reasons: [],
              revision: detail.revision,
              version: 2,
              changes: [{ field: "dimensions", before: [9, 7, 5], after: [9, 7, 4] }],
            },
          ],
        },
        fields: [
          { id: "capture_width", label: "Width" },
          { id: "capture_height", label: "Height" },
          { id: "description", label: "Description" },
          { id: "links", label: "Links" },
        ],
      } satisfies SubmissionView);
    }
    case "/v1/submissions/00000000-0000-4000-8000-000000000032": {
      const queued = queuedSubmission(
        "00000000-0000-4000-8000-000000000032",
        "edit",
        "reply",
        week,
      );
      return json({
        submission: queued.submission.submission,
        base_revision: detail.revision,
        vote_session_id: null,
        facts: {},
        review_revision: detail.revision,
        reviewed_facts: {},
        comment: "Measured again in game",
        changes: [{ field: "dimensions", before: [9, 7, 5], after: [9, 7, 4] }],
        conversation: { awaiting: "staff", entries: [], notes: true, as_staff: true },
      } satisfies SubmissionView);
    }
    case "/v1/submissions/00000000-0000-4000-8000-000000000031/record-preview":
    case "/v1/submissions/00000000-0000-4000-8000-000000000032/record-preview": {
      return json({
        revision: detail.revision,
        evaluated_at: frozenDate,
        missing_fields: [],
        records: [],
      } satisfies RecordPreview);
    }
    case "/v1/vote-sessions/31": {
      return json({
        id: 31,
        kind: "build",
        status: "open",
        result: "pending",
        pass_threshold: 3,
        fail_threshold: -3,
        quorum: 5,
        staff_review_at: null,
        awaits_staff: false,
        denial_reasons: {},
        build_id: 1,
        options: [
          { id: "up", label: null, choice: "up", multiplier: 1, position: 0 },
          { id: "down", label: null, choice: "down", multiplier: -1, position: 1 },
        ],
        tallies: { raw: {}, weighted: {}, upvotes: 2, downvotes: 1, net: 1, ballots: 3 },
        poll: null,
        own_selection: null,
        voters: null,
        viewer: { eligible: true, weight: 1, refusal: null },
      } satisfies VoteSessionDetail);
    }
    case "/v1/submissions/inbox": {
      return page([] satisfies DraftSummaryResponse[]);
    }
    case "/v1/submissions/revisions": {
      return page([
        {
          id: "00000000-0000-4000-8000-000000000041",
          run_id: "00000000-0000-4000-8000-000000000042",
          source_message_id: "1",
          source_content: null,
          source_link: null,
          linked_builds: [detail],
          build: detail,
          spec: {},
          build_id: 1,
          expected_revision: 1,
          before: { normal_opening_time: 20 },
          after: { normal_opening_time: 18 },
          expires_at: new Date(Date.now() + 3 * 86_400_000).toISOString(),
          status: "pending",
          created_at: week,
          applied_at: null,
          applied_revision: null,
        },
      ] satisfies RecalculationProposalResponse[]);
    }
    case "/v1/review-queues/catalogue": {
      const queued = (id: number, notes: string[]) => ({
        id,
        revision: catalogueIssue(id).revision,
        date: "2024-07-27",
        creators: ["CircuitSage"],
        sources: ["3"],
        attachments: ["first", "second"],
        notes,
        questions: catalogueIssue(id).questions,
        conflict: false,
      });
      return json({
        builds: [queued(1, []), queued(2, catalogueIssue(2).notes)],
        groups: [{ topic: "attachments", builds: [1, 2], count: 2 }],
      } satisfies ReviewIndex);
    }
    case "/v1/review-queues/submissions/items": {
      if (url.searchParams.get("view") !== "open") return page([]);
      return page([
        queuedSubmission("00000000-0000-4000-8000-000000000031", "new_build", "vote", week),
        queuedSubmission("00000000-0000-4000-8000-000000000032", "edit", "reply", week),
      ]);
    }
    case "/v1/review-queues/sizes/items": {
      const [build] = openingRecord(7, 70).holders;
      const scaling =
        build?.scaling?.kind === "expandable" ? { ...build.scaling, at: null, volume: null } : null;
      return page([
        {
          build: build === undefined ? null : { ...build, scaling },
          id: "1",
          subject: "build",
          subject_id: "1",
          needs: ["volume", "limits"],
        },
      ] satisfies ReviewItem[]);
    }
    case "/v1/review-queues/versions/items": {
      return page([
        {
          build: detail,
          id: "1:Java 1.21.4",
          subject: "build",
          subject_id: "1",
          description: "Java 1.21.4",
        },
      ] satisfies ReviewItem[]);
    }
    case "/v1/tags/review/one-off": {
      return page([
        {
          kind: "restriction",
          name: "Full-seamles",
          build: detail,
          suggestions: ["full_seamless"],
          excerpt: { before: "3x3 door, ", name: "full-seamles", after: ", 81 blocks" },
        },
        { kind: "pattern", name: "Cake funnel", build: detail, suggestions: [], excerpt: null },
      ] satisfies OneOffNameView[]);
    }
    case "/v1/tags/review": {
      return page([
        {
          kind: "restriction",
          name: "Fully-seamless",
          builds: 2,
          examples: [detail],
          proposal: null,
        },
        {
          kind: "showcase",
          name: "Seamless",
          builds: 1,
          examples: [detail],
          proposal: {
            id: 5,
            revision: 1,
            edition: "Java",
            name: "Seamless",
            query_name: null,
            value_type: "none",
            status: "pending",
            created_at: week,
            proposer: actor,
          },
        },
      ] satisfies ReviewedNameView[]);
    }
    case "/v1/creators/suggestions": {
      return page([
        creditSuggestion({
          id: 9,
          subject: "RedFox",
          created_at: week,
          evidence: [
            { platform: "discord", value: "squidder", verified: true },
            { platform: "java", value: "RedFox", verified: true },
          ],
          source: "My channel links to this account.",
        }),
      ]);
    }
    default: {
      return undefined;
    }
  }
}
