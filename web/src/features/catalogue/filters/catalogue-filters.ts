import type {
  AttachmentKind,
  BuildKind,
  CategorySearch,
  Flight,
  SetMatchMode,
} from "@/generated/types.gen";
import {
  type QueryState,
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
type DoorType = (typeof DOOR_TYPES)[number];

/** Extender directions in choice order. */
export const EXTENDER_DIRECTIONS = [
  "Horizontal",
  "Upward",
  "Downward",
] as const satisfies readonly NonNullable<CategorySearch["extender_direction"]>[];
type ExtenderDirection = (typeof EXTENDER_DIRECTIONS)[number];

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

const SIZE = ["width", "height", "depth", "volume"] as const;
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
/** What a flying machine's movements must fit to count. */
export const MOVEMENT = ["speed", "push_limit", "pinhole_size"] as const;
/** The measurements that only one kind of build has among its main filters. */
export const KIND_MEASUREMENTS = ["length", ...MOVEMENT] as const;
export const MEASUREMENTS = [
  "length",
  ...SIZE,
  ...ENTRANCE_TIMINGS,
  ...EXTENDER_TIMINGS,
  ...MOVEMENT,
] as const;
export type Measurement = (typeof MEASUREMENTS)[number];
export type Bound = `${Measurement}_${"min" | "max"}`;
export const boundsFor = (measures: readonly Measurement[]): Bound[] =>
  measures.flatMap((m) => [`${m}_min`, `${m}_max`] as const);
/** The measurements a kind of build has. `own` ones matter most and sit with its main filters. */
export function measurementsFor(kind: BuildKind | "all"): {
  own: readonly Measurement[];
  size: readonly Measurement[];
  timings: readonly Measurement[];
} {
  switch (kind) {
    case "all": {
      return { own: [], size: SIZE, timings: [...ENTRANCE_TIMINGS, ...EXTENDER_TIMINGS] };
    }
    case "extender": {
      return { own: ["length"], size: SIZE, timings: EXTENDER_TIMINGS };
    }
    case "flying_machine": {
      return { own: MOVEMENT, size: SIZE, timings: [] };
    }
    case "utility": {
      return { own: [], size: SIZE, timings: [] };
    }
    default: {
      return { own: [], size: SIZE, timings: ENTRANCE_TIMINGS };
    }
  }
}
const bounds = boundsFor(MEASUREMENTS);
const boundFields = Object.fromEntries(
  bounds.map((key) => [key, key.startsWith("speed_") ? decimal : integer]),
) as Record<Bound, typeof integer>;
export type CatalogueFilters = {
  /** The door or entrance opening to list, such as `3x3`; empty for any, and for other kinds. */
  opening: string;
  /** The door type to list; null for any, and always null for other kinds. */
  doorType: DoorType | null;
  /** The extender direction to list; null for any, and always null for other kinds. */
  direction: ExtenderDirection | null;
  /** The flying machine category to list; null for any, and always null for other kinds. */
  flight: Flight | null;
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
  /** Creator name IDs on the same build. */
  creators: string[];
  creatorMatch: SetMatchMode;
  /** Media one build must have, all of it. */
  attachments: AttachmentKind[];
  measurements: Partial<Record<Bound, number>>;
};

/** Whether `state` narrows the listing beyond its kind and scope. */
export function hasFilters(state: CatalogueFilters): boolean {
  return (
    Object.keys(state.measurements).length > 0 ||
    state.opening !== "" ||
    state.doorType !== null ||
    state.direction !== null ||
    state.flight !== null ||
    state.patterns.length > 0 ||
    state.restrictionMatch === "exact" ||
    state.restrictions.length > 0 ||
    state.tags.length > 0 ||
    state.creators.length > 0 ||
    state.attachments.length > 0
  );
}

const filters = {
  ...boundFields,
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

export const filterFields = { ...filters, q: trimmedText };

/** Clear the catalogue filters while keeping the search and listing preferences. */
export const NO_FILTERS = Object.fromEntries(
  Object.keys(filters).map((field) => [field, null]),
) as Record<keyof typeof filters, null>;

function repeatedIds(params: URLSearchParams, key: string): readonly string[] {
  return repeated(params, key).filter((value) => /^[1-9]\d{0,8}$/.test(value));
}

function repeatedAttachments(params: URLSearchParams, key: string): readonly AttachmentKind[] {
  const values = repeated(params, key);
  return ATTACHMENTS.filter((kind) => values.includes(kind));
}

export function readCatalogueFilters(
  query: QueryState<typeof filterFields>,
  kind: BuildKind | "all" | null,
): CatalogueFilters {
  const { own, size, timings } = measurementsFor(kind ?? "all");
  const measurements: CatalogueFilters["measurements"] = {};
  for (const bound of boundsFor([...own, ...size, ...timings])) {
    const value = query[bound];
    if (value !== undefined && value >= 0) measurements[bound] = value;
  }
  return {
    measurements,
    opening: kind === "door" || kind === "entrance" ? query.opening : "",
    doorType: kind === "door" ? (fromLowercase(DOOR_TYPES, query.door_type) ?? null) : null,
    direction:
      kind === "extender" ? (fromLowercase(EXTENDER_DIRECTIONS, query.direction) ?? null) : null,
    flight: kind === "flying_machine" ? (fromLowercase(FLIGHTS, query.flight) ?? null) : null,
    // Flying machines have no patterns.
    patterns: kind === "flying_machine" ? [] : [...new Set(query.pattern)],
    patternMatch: (kind === "flying_machine" ? undefined : query.pattern_match) ?? "any",
    restrictions: [...new Set(query.restriction)],
    restrictionMatch: query.restriction_match ?? "all",
    tags: [...new Set(query.tag)],
    creators: [...new Set(query.creator)],
    creatorMatch: query.creator_match ?? "any",
    attachments: [...query.has],
  };
}

export function catalogueFilterQuery(state: CatalogueFilters) {
  return {
    ...state.measurements,
    opening: state.opening === "" ? undefined : state.opening,
    door_orientation: state.doorType === null ? undefined : [state.doorType],
    extender_direction: state.direction === null ? undefined : [state.direction],
    flight: state.flight ?? undefined,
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
    has: state.attachments.length > 0 ? state.attachments : undefined,
  };
}
