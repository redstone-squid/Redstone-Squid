import { mapValues, omit, pick } from "es-toolkit";
import type {
  AttachmentKind,
  BuildKind,
  BuildsFilter,
  CategorySearch,
  Flight,
  MeasurementRange,
} from "@/generated/types.gen";
import {
  type QueryPatch,
  type QueryState,
  type QueryValue,
  decimal,
  fromLowercase,
  integer,
  lowercase,
  oneOf,
  repeated,
  trimmedText,
} from "@/navigation/query";

/** Build kinds in tab order. Builds of no recognized kind have no tab. */
export const BUILD_KINDS = [
  "door",
  "entrance",
  "extender",
  "flying_machine",
  "utility",
] as const satisfies readonly BuildKind[];

/** The tab for `kind`, or null when it has none. */
export const kindTab = (kind: BuildKind | null) =>
  BUILD_KINDS.find((each) => each === kind) ?? null;

/** Door types in choice order. */
export const DOOR_TYPES = ["Door", "Skydoor", "Trapdoor"] as const;

/** Extender directions in choice order. */
export const EXTENDER_DIRECTIONS = [
  "Horizontal",
  "Upward",
  "Downward",
] as const satisfies readonly NonNullable<CategorySearch["extender_direction"]>[];

/** What a flying machine can do, in choice order. */
export const FLIGHTS = [
  "Horizontal",
  "2-way Horizontal",
  "4-way Horizontal",
  "Upward",
  "Downward",
  "2-way Vertical",
  "Diagonal",
  "2-way Diagonal",
] as const satisfies readonly Flight[];

/** Media a listing can require, in choice order. */
export const ATTACHMENTS = [
  "image",
  "video",
  "schematic",
] as const satisfies readonly AttachmentKind[];

export const SIZE = ["width", "height", "depth", "volume"] as const;
const ENTRANCE_TIMINGS = [
  "opening_time",
  "closing_time",
  "visible_opening_time",
  "visible_closing_time",
  "opening_reset_time",
  "closing_reset_time",
] as const;
const EXTENDER_TIMINGS = [
  "extension_time",
  "retraction_time",
  "extension_reset_time",
  "retraction_reset_time",
] as const;
/** What a flying machine has measured. A movement must fit the first three to count. */
export const FLYING_MACHINE = ["speed", "push_limit", "pinhole_size", "piston_count"] as const;
const MEASUREMENTS = [
  "length",
  ...SIZE,
  ...ENTRANCE_TIMINGS,
  ...EXTENDER_TIMINGS,
  ...FLYING_MACHINE,
] as const satisfies readonly MeasurementRange["measurement"][];
export type Measurement = (typeof MEASUREMENTS)[number];
type Bound = `${Measurement}_${"min" | "max"}`;
export const boundsFor = (measures: readonly Measurement[]): Bound[] =>
  measures.flatMap((m) => [`${m}_min`, `${m}_max`] as const);

type KindFilters = {
  /** The fields that not every kind has. */
  fields: readonly ("opening" | "door_type" | "direction" | "flight" | "pattern")[];
  /** Measurements that sit with the kind's main filters. */
  main: readonly Measurement[];
  timings: readonly Measurement[];
};
const KIND_FILTERS: Record<(typeof BUILD_KINDS)[number], KindFilters> = {
  door: { fields: ["opening", "door_type", "pattern"], main: [], timings: ENTRANCE_TIMINGS },
  entrance: { fields: ["opening", "pattern"], main: [], timings: ENTRANCE_TIMINGS },
  extender: { fields: ["direction", "pattern"], main: ["length"], timings: EXTENDER_TIMINGS },
  flying_machine: { fields: ["flight"], main: FLYING_MACHINE, timings: [] },
  utility: { fields: ["pattern"], main: [], timings: [] },
};
/** What a listing of `kind` can filter by, besides what every kind has. Null lists every kind. */
export function filtersFor(kind: BuildKind | null): KindFilters {
  const tab = kindTab(kind);
  return tab === null
    ? { fields: ["pattern"], main: [], timings: [...ENTRANCE_TIMINGS, ...EXTENDER_TIMINGS] }
    : KIND_FILTERS[tab];
}

/** What either listing can filter by, as an account saves it. A null `kind` lists every kind. */
export type CatalogueFilters = Omit<BuildsFilter, "listing" | "edition" | "version" | "sort">;

/** The filters' fields in an address. */
const fields = {
  ...(Object.fromEntries(
    boundsFor(MEASUREMENTS).map((key) => [key, key.startsWith("speed_") ? decimal : integer]),
  ) as Record<Bound, typeof integer>),
  opening: trimmedText,
  door_type: oneOf(DOOR_TYPES.map(lowercase)),
  direction: oneOf(EXTENDER_DIRECTIONS.map(lowercase)),
  flight: oneOf(FLIGHTS.map(lowercase)),
  pattern: repeated,
  pattern_match: oneOf(["all", "exact"]),
  restriction: repeated,
  restriction_match: oneOf(["any", "all", "exact"]),
  tag: repeated,
  creator: repeatedIds,
  creator_match: oneOf(["all", "exact"]),
  has: repeatedAttachments,
} as const;

export const filterFields = { ...fields, q: trimmedText };

/** Clear the catalogue filters while keeping the search and listing preferences. */
export const NO_FILTERS = mapValues(fields, () => null);

/** Clear the filters that mostly mean nothing to another kind of build. */
export const NO_KIND_FILTERS = pick(NO_FILTERS, [
  "opening",
  "door_type",
  "direction",
  "flight",
  "restriction",
  "restriction_match",
  ...boundsFor(["length", ...FLYING_MACHINE]),
]);

function repeatedIds(params: URLSearchParams, key: string): readonly string[] {
  return repeated(params, key).filter((value) => /^[1-9]\d{0,8}$/.test(value));
}

function repeatedAttachments(params: URLSearchParams, key: string): readonly AttachmentKind[] {
  const values = repeated(params, key);
  return ATTACHMENTS.filter((kind) => values.includes(kind));
}

/** Read the filters that a listing of `kind` has, ignoring the rest of the address. */
export function readCatalogueFilters(
  query: QueryState<typeof filterFields>,
  kind: BuildKind | null,
): CatalogueFilters {
  const { fields, main, timings } = filtersFor(kind);
  const measures = new Set<Measurement>([...main, ...SIZE, ...timings]);
  const bound = (key: Bound) => {
    const value = query[key];
    return value !== undefined && value >= 0 ? value : null;
  };
  return {
    q: query.q,
    kind,
    opening: fields.includes("opening") ? query.opening : "",
    door_orientation:
      (fields.includes("door_type") ? fromLowercase(DOOR_TYPES, query.door_type) : null) ?? null,
    extender_direction:
      (fields.includes("direction") ? fromLowercase(EXTENDER_DIRECTIONS, query.direction) : null) ??
      null,
    flight: (fields.includes("flight") ? fromLowercase(FLIGHTS, query.flight) : null) ?? null,
    patterns: fields.includes("pattern") ? [...new Set(query.pattern)] : [],
    pattern_match: (fields.includes("pattern") ? query.pattern_match : null) ?? "any",
    restrictions: [...new Set(query.restriction)],
    restriction_match: query.restriction_match ?? "all",
    tags: [...new Set(query.tag)],
    creators: [...new Set(query.creator)].map(Number),
    creator_match: query.creator_match ?? "any",
    measurements: MEASUREMENTS.filter((measurement) => measures.has(measurement))
      .map((measurement) => ({
        measurement,
        min: bound(`${measurement}_min`),
        max: bound(`${measurement}_max`),
      }))
      .filter(({ min, max }) => min !== null || max !== null),
    attachments: [...query.has],
  };
}

/** `value` as an address spells it, or null, which leaves it out, when it is the `usual` one. */
export const unless = <Value>(value: Value, usual: NoInfer<Value>): Value | null =>
  value === usual ? null : value;

/**
 * Undo `readCatalogueFilters`. Values chosen in a different order give the same address, which is
 * how the saved filters find the one in use.
 */
export function writeCatalogueFilters(
  filters: CatalogueFilters,
): QueryPatch<QueryState<typeof filterFields>> {
  const { door_orientation, extender_direction, flight, patterns, restrictions, creators } =
    filters;
  const bounds: Partial<Record<Bound, number | null>> = {};
  for (const measurement of MEASUREMENTS) {
    const range = filters.measurements.find((each) => each.measurement === measurement);
    if (range === undefined) continue;
    bounds[`${measurement}_min`] = range.min;
    bounds[`${measurement}_max`] = range.max;
  }
  return {
    q: unless(filters.q, ""),
    opening: unless(filters.opening, ""),
    door_type: door_orientation === null ? null : lowercase(door_orientation),
    direction: extender_direction === null ? null : lowercase(extender_direction),
    flight: flight === null ? null : lowercase(flight),
    pattern: patterns.toSorted(),
    pattern_match:
      patterns.length === 0 || filters.pattern_match === "any" ? null : filters.pattern_match,
    restriction: restrictions.toSorted(),
    restriction_match:
      (restrictions.length === 0 && filters.restriction_match === "any") ||
      filters.restriction_match === "all"
        ? null
        : filters.restriction_match,
    tag: filters.tags.toSorted(),
    creator: creators.toSorted((a, b) => a - b).map(String),
    creator_match:
      creators.length === 0 || filters.creator_match === "any" ? null : filters.creator_match,
    has: ATTACHMENTS.filter((kind) => filters.attachments.includes(kind)),
    ...bounds,
  };
}

/** Whether filters written to an address narrow the listing. The search doesn't count. */
export const narrows = (written: QueryPatch<QueryState<typeof filterFields>>): boolean =>
  Object.values<QueryValue | null | undefined>(omit(written, ["q"])).some(
    (value) => value != null && !(typeof value === "object" && value.length === 0),
  );

/** The API's parameters for the filters, as the lists of both builds and records take them. */
export function catalogueFilterQuery(filters: CatalogueFilters) {
  const { patterns, restrictions, creators, pattern_match, restriction_match, creator_match } =
    filters;
  const some = <Value>(values: Value[]) => (values.length > 0 ? values : undefined);
  const bounds: Partial<Record<Bound, number>> = {};
  for (const { measurement, min, max } of filters.measurements) {
    if (min !== null) bounds[`${measurement}_min`] = min;
    if (max !== null) bounds[`${measurement}_max`] = max;
  }
  return {
    ...bounds,
    opening: filters.opening === "" ? undefined : filters.opening,
    door_orientation: filters.door_orientation === null ? undefined : [filters.door_orientation],
    extender_direction:
      filters.extender_direction === null ? undefined : [filters.extender_direction],
    flight: filters.flight ?? undefined,
    tag_slug: some(filters.tags),
    pattern_slug: some(patterns),
    pattern_match: patterns.length > 0 && pattern_match !== "any" ? pattern_match : undefined,
    restriction_slug: some(restrictions),
    restriction_match:
      (restrictions.length > 0 || restriction_match === "exact") && restriction_match !== "all"
        ? restriction_match
        : undefined,
    creator_name_id: some(creators),
    creator_match: creators.length > 0 && creator_match !== "any" ? creator_match : undefined,
    has: some(filters.attachments),
  };
}
