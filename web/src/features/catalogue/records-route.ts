import type {
  BuildKind,
  CategorySearch,
  RecordListSort,
  RecordCriterion,
  RecordEditionReleases,
  RecordView,
  SetMatchMode,
} from "@/generated/types.gen";
import {
  type QueryState,
  integer,
  oneOf,
  repeated,
  scalar,
  text,
  trimmedText,
} from "@/navigation/query";
import { defineDynamicRoute, defineRoute } from "@/navigation/route";

export type Edition = RecordView["edition"];
const EDITIONS = ["Java", "Bedrock"] as const satisfies readonly Edition[];
export type RecordScope = { edition: Edition; scope: string };

declare module "@/navigation/route" {
  // eslint-disable-next-line @typescript-eslint/consistent-type-definitions -- Context keys use interface merging.
  interface NavigationContext {
    recordScope?: RecordScope;
  }
}

export const recordsEntry = defineRoute("/records", { scope: text });

/** Missing and malformed scope values use all-time. */
export const readRecordScope = (value: string | null | undefined): string =>
  /^(?:[a-z][a-z0-9_-]{0,63}|\d{1,5})$/.exec(value ?? "")?.[0] ?? "all_time";

export const recordDetail = defineDynamicRoute(
  "/records/:edition/:id",
  { version: text },
  ({ recordScope }, { edition }) =>
    recordScope?.edition.toLowerCase() === edition && recordScope.scope !== "all_time"
      ? { version: recordScope.scope }
      : {},
);
const recordReport = defineDynamicRoute("/records/:edition/:id/report");
const releases = defineDynamicRoute("/records/:edition/releases", { page: integer, scope: text });

export function recordDetailRoute(edition: Edition, id: number | string, slug = "") {
  return recordDetail({
    edition: edition.toLowerCase(),
    id: slug === "" ? id : `${id}-${slug}`,
  });
}

export const recordReportRoute = (edition: Edition, id: number, slug: string) =>
  recordReport({ edition: edition.toLowerCase(), id: slug === "" ? id : `${id}-${slug}` });

/** Offer every release with current results, each listing the records at that release. */
export function recordReleaseChoices(url: URL, { edition, releases }: RecordEditionReleases) {
  return releases.map((release) => ({
    release,
    href: scopeHref(url, edition, String(release.version_id)),
  }));
}

/** Switch edition or version, keeping filters and starting on the first page. */
export function scopeHref(url: URL, edition: Edition, scope: string): string {
  return recordsRoute(edition).from(
    url,
    { query: { page: null } },
    { recordScope: { edition, scope } },
  );
}

export const releasesRoute = (edition: Edition) => releases({ edition: edition.toLowerCase() });

export function releasesHref(url: URL, edition: Edition, keepScope: boolean): string {
  return releasesRoute(edition).from(url, {
    query: { page: null, scope: keepScope ? undefined : null },
  });
}

/** The edition a path segment names, or undefined for any other segment. */
export const readEdition = (segment: string | undefined): Edition | undefined =>
  EDITIONS.find((edition) => edition.toLowerCase() === segment);

/** Build kinds in tab order. */
export const BUILD_KINDS = [
  "door",
  "entrance",
  "extender",
  "utility",
] as const satisfies readonly BuildKind[];

/** Records tabs in order: every kind together, then each kind. Doors are the default. */
export const RECORD_KINDS = ["all", ...BUILD_KINDS] as const;
type RecordsKind = (typeof RECORD_KINDS)[number];

/** Criteria in column order: the headline measurements first, compound ones last. */
export const CRITERION_COLUMNS = [
  "smallest",
  "fastest",
  "first",
  "fastest_smallest",
  "smallest_fastest",
  "frontier",
] as const satisfies readonly RecordCriterion[];

/** Door types in choice order. */
export const DOOR_TYPES = ["Door", "Skydoor", "Trapdoor"] as const;
type DoorType = (typeof DOOR_TYPES)[number];

/** Extender directions in choice order. */
export const EXTENDER_DIRECTIONS = [
  "Horizontal",
  "Upward",
  "Downward",
] as const satisfies readonly NonNullable<CategorySearch["extender_direction"]>[];
type ExtenderDirection = (typeof EXTENDER_DIRECTIONS)[number];

export const RECORD_SORTS = [
  "catalogue",
  "recently_changed",
] as const satisfies readonly RecordListSort[];
export type RecordsSort = (typeof RECORD_SORTS)[number];

/**
 * Ways to show the listing: `series` lists one criterion's records by size under each pattern;
 * `grid` puts any criteria side by side for each category.
 */
export const RECORD_VIEWS = ["series", "grid"] as const;
export type RecordsView = (typeof RECORD_VIEWS)[number];

const SIZE = ["width", "height", "depth", "volume"] as const;
const EXTENDER_SIZE = ["length", ...SIZE] as const;
const ENTRANCE_SPEED = ["opening_time", "closing_time"] as const;
const EXTENDER_SPEED = ["extension_time", "retraction_time"] as const;
const MEASUREMENTS = [...EXTENDER_SIZE, ...ENTRANCE_SPEED, ...EXTENDER_SPEED] as const;
export type Measurement = (typeof MEASUREMENTS)[number];
export type Bound = `${Measurement}_${"min" | "max"}`;
export const boundsFor = (measures: readonly Measurement[]): Bound[] =>
  measures.flatMap((m) => [`${m}_min`, `${m}_max`] as const);
export function measurementsFor(kind: RecordsKind) {
  const speed =
    kind === "all"
      ? [...ENTRANCE_SPEED, ...EXTENDER_SPEED]
      : kind === "extender"
        ? EXTENDER_SPEED
        : kind === "utility"
          ? []
          : ENTRANCE_SPEED;
  return { size: kind === "extender" ? EXTENDER_SIZE : SIZE, speed };
}
const bounds = boundsFor(MEASUREMENTS);
const boundFields = Object.fromEntries(bounds.map((key) => [key, integer])) as Record<
  Bound,
  typeof integer
>;
export type CatalogueFilters = {
  /** The door opening expression to list, such as `3x3`; empty for any, and for other kinds. */
  opening: string;
  /** The door type to list; null for any, and always null for other kinds. */
  doorType: DoorType | null;
  /** The extender direction to list; null for any, and always null for other kinds. */
  direction: ExtenderDirection | null;
  patterns: string[];
  patternMatch: SetMatchMode;
  /**
   * Restriction slugs. Under `any` and `all` a stronger tier also matches; `exact` with none
   * chosen lists only unrestricted ones.
   */
  restrictions: string[];
  restrictionMatch: SetMatchMode;
  /** Other tag slugs, such as showcase labels, every one of which a record must have. */
  tags: string[];
  /** Creator name IDs on one current holder build. */
  creators: string[];
  creatorMatch: SetMatchMode;
  measurements: Partial<Record<Bound, number>>;
};

export type RecordsState = CatalogueFilters & {
  edition: Edition;
  kind: RecordsKind;
  scope: string;
  /** Always `grid` for every kind together, since series compare one kind's sizes. */
  view: RecordsView;
  /**
   * Criteria to list, in column order; empty lists every criterion. The series view always
   * names exactly one, smallest unless the query picks another.
   */
  criteria: RecordCriterion[];
  sort: RecordsSort;
};

/** A query update that removes every filter, keeping the kind, scope, view and sort. */
export const NO_FILTERS = {
  ...Object.fromEntries(bounds.map((key) => [key, null])),
  opening: null,
  door_type: null,
  direction: null,
  pattern: null,
  pattern_match: null,
  restriction: null,
  restriction_match: null,
  tag: null,
  creator: null,
  creator_match: null,
} as const;

/** Whether `state` narrows the listing beyond its kind and scope. */
export function hasFilters(state: CatalogueFilters): boolean {
  return (
    Object.keys(state.measurements).length > 0 ||
    state.opening !== "" ||
    state.doorType !== null ||
    state.direction !== null ||
    state.patterns.length > 0 ||
    state.restrictionMatch === "exact" ||
    state.restrictions.length > 0 ||
    state.tags.length > 0 ||
    state.creators.length > 0
  );
}

export const filterFields = {
  ...boundFields,
  q: trimmedText,
  opening: trimmedText,
  door_type: oneOf(DOOR_TYPES),
  direction: oneOf(EXTENDER_DIRECTIONS),
  pattern: repeated,
  pattern_match: oneOf(["all", "exact"]),
  restriction: repeated,
  restriction_match: oneOf(["any", "exact"]),
  tag: repeated,
  creator: repeatedIds,
  creator_match: oneOf(["all", "exact"]),
} as const;

const listing = defineDynamicRoute(
  "/records/:edition",
  {
    ...filterFields,
    kind: oneOf(RECORD_KINDS),
    scope: scalar(readRecordScope),
    view: oneOf(RECORD_VIEWS),
    criterion: repeatedCriteria,
    sort: oneOf(RECORD_SORTS),
    page: integer,
  },
  ({ recordScope }, { edition }) =>
    recordScope?.edition.toLowerCase() === edition
      ? { scope: recordScope.scope === "all_time" ? null : recordScope.scope }
      : {},
);

function repeatedCriteria(params: URLSearchParams, key: string): readonly RecordCriterion[] {
  const values = repeated(params, key);
  return CRITERION_COLUMNS.filter((criterion) => values.includes(criterion));
}

function repeatedIds(params: URLSearchParams, key: string): readonly string[] {
  return repeated(params, key).filter((value) => /^[1-9]\d{0,8}$/.test(value));
}

/** The records listing of one edition. */
export const recordsRoute = (edition: Edition) => listing({ edition: edition.toLowerCase() });

export function readRecordsState(edition: Edition, params: URLSearchParams): RecordsState {
  const query = recordsRoute(edition).read(params);
  const kind = query.kind ?? "door";
  const view = kind === "all" ? "grid" : (query.view ?? "series");
  return {
    ...readCatalogueFilters(query, kind),
    edition,
    kind,
    scope: query.scope,
    view,
    criteria: view === "series" ? [query.criterion[0] ?? "smallest"] : [...query.criterion],
    sort: query.sort ?? "catalogue",
  };
}

export function readCatalogueFilters(
  query: QueryState<typeof filterFields>,
  kind: RecordsKind | null,
): CatalogueFilters {
  const { size, speed } = measurementsFor(kind ?? "all");
  const measurements: RecordsState["measurements"] = {};
  for (const bound of boundsFor([...size, ...speed])) {
    const value = query[bound];
    if (value !== undefined && value >= 0) measurements[bound] = value;
  }
  return {
    measurements,
    opening: kind === "door" ? query.opening : "",
    doorType: kind === "door" ? (query.door_type ?? null) : null,
    direction: kind === "extender" ? (query.direction ?? null) : null,
    patterns: [...new Set(query.pattern)],
    patternMatch: query.pattern_match ?? "any",
    restrictions: [...new Set(query.restriction)],
    restrictionMatch: query.restriction_match ?? "all",
    tags: [...new Set(query.tag)],
    creators: [...new Set(query.creator)],
    creatorMatch: query.creator_match ?? "any",
  };
}

/** The records API's filter parameters for `state`, as `/categories` and `/choices` take them. */
export function recordsFilterQuery(state: RecordsState) {
  return {
    ...catalogueFilterQuery(state),
    edition: state.edition,
    version: state.scope,
    build_kind: state.kind === "all" ? undefined : [state.kind],
    criterion: state.criteria.length > 0 ? state.criteria : undefined,
  };
}

export function catalogueFilterQuery(state: CatalogueFilters) {
  return {
    ...state.measurements,
    opening: state.opening === "" ? undefined : state.opening,
    door_orientation: state.doorType === null ? undefined : [state.doorType],
    extender_direction: state.direction === null ? undefined : [state.direction],
    tag_slug: state.tags.length > 0 ? state.tags : undefined,
    pattern_slug: state.patterns.length > 0 ? state.patterns : undefined,
    pattern_match:
      state.patterns.length > 0 && state.patternMatch !== "any" ? state.patternMatch : undefined,
    restriction_slug: state.restrictions.length > 0 ? state.restrictions : undefined,
    restriction_match:
      (state.restrictions.length > 0 || state.restrictionMatch === "exact") &&
      state.restrictionMatch !== "all"
        ? state.restrictionMatch
        : undefined,
    creator_name_id: state.creators.length > 0 ? state.creators.map(Number) : undefined,
    creator_match:
      state.creators.length > 0 && state.creatorMatch !== "any" ? state.creatorMatch : undefined,
  };
}
