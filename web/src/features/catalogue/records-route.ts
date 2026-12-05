import type {
  BuildKind,
  RecordCategorySort,
  RecordCriterion,
  RecordEditionReleases,
  RecordView,
} from "@/generated/types.gen";
import { Route } from "@/navigation/route";
import { readOpening } from "./door-opening";

export type Edition = RecordView["edition"];
export type RecordScope = { edition: Edition; scope: string };

declare module "@/navigation/route" {
  // eslint-disable-next-line @typescript-eslint/consistent-type-definitions -- Context keys use interface merging.
  interface NavigationContext {
    recordScope?: RecordScope;
  }
}

export const recordsEntry = new Route<{ scope: string }>("/records");

/** Missing and malformed scope values use all-time. */
export const readRecordScope = (value: string | null | undefined): string =>
  /^(?:[a-z][a-z0-9_-]{0,63}|\d{1,5})$/.exec(value ?? "")?.[0] ?? "all_time";

export function recordDetailRoute(edition: Edition, id: number | string, slug = "") {
  const segment = slug === "" ? String(id) : `${String(id)}-${encodeURIComponent(slug)}`;
  return new Route<{ version: string }>(`${editionPath(edition)}/${segment}`, ({ recordScope }) =>
    recordScope?.edition === edition && recordScope.scope !== "all_time"
      ? { version: recordScope.scope }
      : {},
  );
}

/** Each edition has its own catalogue under `/records/<edition>`. */
const EDITIONS = ["Java", "Bedrock"] as const satisfies readonly Edition[];

/** The catalogue of `edition`, unlocalized, such as `/records/java`. */
export const editionPath = (edition: Edition): string => `/records/${edition.toLowerCase()}`;

/** Every version of `edition` a catalogue lists, for readers whose version picker can't search. */
export const releasesPath = (edition: Edition): string => `${editionPath(edition)}/releases`;

/** Offer every release with current standings, each listing the records at that release. */
export function recordReleaseChoices(url: URL, { edition, releases }: RecordEditionReleases) {
  return releases.map((release) => ({
    release,
    href: scopeHref(url, edition, String(release.version_id)),
  }));
}

/**
 * The records `url` lists, in `edition` at `scope`, starting from the first page. Filters
 * carry over between editions too, though a tag one edition lacks lists nothing.
 */
export function scopeHref(url: URL, edition: Edition, scope: string): string {
  const destination = recordsRoute(edition);
  const target = new URL(url);
  target.pathname = destination.path;
  target.hash = "";
  target.searchParams.delete("scope");
  return destination.at(target, { recordScope: { edition, scope } }).update({ page: null });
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
export type RecordsKind = (typeof RECORD_KINDS)[number];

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

const SORTS = ["catalogue", "recently_changed"] as const satisfies readonly RecordCategorySort[];

/**
 * Ways to show the listing: `series` lists one criterion's records by size under each pattern;
 * `grid` puts any criteria side by side for each category.
 */
export const RECORD_VIEWS = ["series", "grid"] as const;
export type RecordsView = (typeof RECORD_VIEWS)[number];

export type RecordsState = {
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
  /** The door opening expression to list, such as `3x3`; empty for any, and for other kinds. */
  opening: string;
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
  opening: null,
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
    state.opening !== "" ||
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
    kind: RecordsKind;
    scope: string;
    view: RecordsView;
    criterion: readonly RecordCriterion[];
    opening: string;
    door_type: DoorType;
    sort: RecordCategorySort;
    pattern: readonly string[];
    pattern_match: "all";
    restrictions: "none";
    restriction: readonly string[];
    tag: readonly string[];
    creator: number;
    page: number;
  }>(editionPath(edition), ({ recordScope }) =>
    recordScope?.edition === edition
      ? { scope: recordScope.scope === "all_time" ? null : recordScope.scope }
      : {},
  );

const pick = <T extends string>(values: readonly T[], value: string | null, fallback: T): T =>
  values.find((candidate) => candidate === value) ?? fallback;

/**
 * The listing named by the query, falling back to doors in all-time for missing or malformed
 * values. All-time is the default because few builds list their supported versions.
 */
export function readRecordsState(edition: Edition, params: URLSearchParams): RecordsState {
  const kind = pick(RECORD_KINDS, params.get("kind"), "door");
  const view = kind === "all" ? "grid" : pick(RECORD_VIEWS, params.get("view"), "series");
  const criteria = CRITERION_COLUMNS.filter((criterion) =>
    params.getAll("criterion").includes(criterion),
  );
  const slugs = (key: string) => [...new Set(params.getAll(key).filter((slug) => slug !== ""))];
  const restrictions = slugs("restriction");
  const creator = /^[1-9]\d{0,8}$/.exec(params.get("creator") ?? "")?.[0];
  return {
    edition,
    kind,
    scope: readRecordScope(params.get("scope")),
    view,
    criteria: view === "series" ? [criteria[0] ?? "smallest"] : criteria,
    opening: kind === "door" ? readOpening(params) : "",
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

/** The records API's filter parameters for `state`, as `/categories` and `/choices` take them. */
export function recordsFilterQuery(state: RecordsState) {
  const all = state.patternMatch === "all" ? state.patterns : [];
  const tags = [...all, ...state.restrictions, ...state.tags];
  return {
    edition: state.edition,
    version: state.scope,
    build_kind: state.kind === "all" ? undefined : [state.kind],
    criterion: state.criteria.length > 0 ? state.criteria : undefined,
    opening: state.opening === "" ? undefined : state.opening,
    door_orientation: state.doorType === null ? undefined : [state.doorType],
    tag_slug: tags.length > 0 ? tags : undefined,
    any_pattern_slug:
      state.patternMatch === "any" && state.patterns.length > 0 ? state.patterns : undefined,
    unrestricted: state.unrestricted || undefined,
    creator_name_id: state.creator === null ? undefined : [state.creator],
  };
}
