import type {
  BuildKind,
  OpeningShape,
  RecordCategorySort,
  RecordCriterion,
  RecordView,
} from "@/generated/types.gen";
import { Route } from "@/navigation/route";
import {
  ANY_DOOR_SIZE,
  doorSizeQuery,
  isAnyDoorSize,
  readDoorSize,
  type DoorSize,
} from "./door-size";

export type Edition = RecordView["edition"];

/** Editions in switcher order. Each has its own catalogue under `/records/<edition>`. */
export const EDITIONS = ["Java", "Bedrock"] as const satisfies readonly Edition[];

/** The catalogue of `edition`, unlocalized, such as `/records/java`. */
export const editionPath = (edition: Edition): string => `/records/${edition.toLowerCase()}`;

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
export type DoorType = (typeof DOOR_TYPES)[number];

const SORTS = ["catalogue", "recently_changed"] as const satisfies readonly RecordCategorySort[];

/**
 * Ways to show the listing: `series` lists one criterion's records by size under each pattern;
 * `grid` puts any criteria side by side for each category.
 */
export const RECORD_VIEWS = ["series", "grid"] as const;
export type RecordsView = (typeof RECORD_VIEWS)[number];

export type RecordsState = {
  edition: Edition;
  kind: BuildKind;
  scope: string;
  view: RecordsView;
  /**
   * Criteria to list, in column order; empty lists every criterion. The series view always
   * names exactly one, smallest unless the query picks another.
   */
  criteria: RecordCriterion[];
  /** Door openings to list; any size for other kinds. */
  size: DoorSize;
  /** The door type to list; null for any, and always null for other kinds. */
  doorType: DoorType | null;
  sort: RecordCategorySort;
  /** Pattern slugs; `patternMatch` says whether a record needs any or all of them. */
  patterns: string[];
  patternMatch: "any" | "all";
  /** Lists only records without restrictions. Ignored when `restrictions` names any. */
  unrestricted: boolean;
  /** Restriction slugs, every one of which a record must have. */
  restrictions: string[];
  /** Other tag slugs, such as showcase labels, every one of which a record must have. */
  tags: string[];
  /** The creator name ID credited on the current holder; null for anyone. */
  creator: number | null;
};

/** A query update that removes every filter, keeping the kind, scope, view and sort. */
export const NO_FILTERS = {
  ...ANY_DOOR_SIZE,
  door_type: null,
  pattern: null,
  pattern_match: null,
  restrictions: null,
  restriction: null,
  tag: null,
  creator: null,
} as const;

/** Whether `state` narrows the listing beyond its kind and scope. */
export function hasFilters(state: RecordsState): boolean {
  return (
    !isAnyDoorSize(state.size) ||
    state.doorType !== null ||
    state.patterns.length > 0 ||
    state.unrestricted ||
    state.restrictions.length > 0 ||
    state.tags.length > 0 ||
    state.creator !== null
  );
}

/** The records listing of one edition. */
export const recordsRoute = (edition: Edition) =>
  new Route<{
    kind: BuildKind;
    scope: string;
    view: RecordsView;
    criterion: readonly RecordCriterion[];
    min_width: number;
    max_width: number;
    min_height: number;
    max_height: number;
    min_depth: number;
    max_depth: number;
    shape: OpeningShape;
    door_type: DoorType;
    sort: RecordCategorySort;
    pattern: readonly string[];
    pattern_match: "all";
    restrictions: "none";
    restriction: readonly string[];
    tag: readonly string[];
    creator: number;
    page: number;
  }>(editionPath(edition));

const pick = <T extends string>(values: readonly T[], value: string | null, fallback: T): T =>
  values.find((candidate) => candidate === value) ?? fallback;

/**
 * The listing named by the query, falling back to doors in all-time for missing or malformed
 * values. All-time is the default because few builds list their supported versions.
 */
export function readRecordsState(edition: Edition, params: URLSearchParams): RecordsState {
  const kind = pick(BUILD_KINDS, params.get("kind"), "door");
  const view = pick(RECORD_VIEWS, params.get("view"), "series");
  const criteria = CRITERION_COLUMNS.filter((criterion) =>
    params.getAll("criterion").includes(criterion),
  );
  const slugs = (key: string) => [...new Set(params.getAll(key).filter((slug) => slug !== ""))];
  const restrictions = slugs("restriction");
  const creator = /^[1-9]\d{0,8}$/.exec(params.get("creator") ?? "")?.[0];
  return {
    edition,
    kind,
    scope: /^(?:[a-z][a-z0-9_-]{0,63}|\d{1,5})$/.exec(params.get("scope") ?? "")?.[0] ?? "all_time",
    view,
    criteria: view === "series" ? [criteria[0] ?? "smallest"] : criteria,
    size: kind === "door" ? readDoorSize(params) : ANY_DOOR_SIZE,
    doorType:
      kind === "door"
        ? (DOOR_TYPES.find((type) => type === params.get("door_type")) ?? null)
        : null,
    sort: pick(SORTS, params.get("sort"), "catalogue"),
    patterns: slugs("pattern"),
    patternMatch: params.get("pattern_match") === "all" ? "all" : "any",
    unrestricted: restrictions.length === 0 && params.get("restrictions") === "none",
    restrictions,
    tags: slugs("tag"),
    creator: creator === undefined ? null : Number(creator),
  };
}

/** The records API's filter parameters for `state`. */
export function recordsFilterQuery(state: RecordsState) {
  const all = state.patternMatch === "all" ? state.patterns : [];
  const tags = [...all, ...state.restrictions, ...state.tags];
  return {
    edition: state.edition,
    version: state.scope,
    build_kind: [state.kind],
    ...doorSizeQuery(state.size),
    door_orientation: state.doorType === null ? undefined : [state.doorType],
    tag_slug: tags.length > 0 ? tags : undefined,
    any_pattern_slug:
      state.patternMatch === "any" && state.patterns.length > 0 ? state.patterns : undefined,
    unrestricted: state.unrestricted || undefined,
    creator_name_id: state.creator === null ? undefined : [state.creator],
  };
}
