import {
  BUILD_KINDS,
  catalogueFilterQuery,
  filterFields,
  readCatalogueFilters,
  hasFilters,
  type CatalogueFilters,
} from "@/features/catalogue/filters/catalogue-filters";
import {
  DEFAULT_RESTRICTIONS,
  isDefaultRestrictions,
} from "@/features/catalogue/filters/restriction-names";
import type { RecordCriterion, RecordEditionReleases, RecordView } from "@/generated/types.gen";
import { isReleaseNumber, releaseNumber } from "@/features/catalogue/releases";
import { integer, oneOf, repeated, scalar, text } from "@/navigation/query";
import { defineDynamicRoute, defineRoute } from "@/navigation/route";

export type Edition = RecordView["edition"];
const EDITIONS = ["Java", "Bedrock"] as const satisfies readonly Edition[];
/** `scope` is `all_time`, a release number or an alias such as `up_to_date`; `version` in addresses. */
export type RecordScope = { edition: Edition; scope: string };

declare module "@/navigation/route" {
  // eslint-disable-next-line @typescript-eslint/consistent-type-definitions -- Context keys use interface merging.
  interface NavigationContext {
    recordScope?: RecordScope;
  }
}

export const recordsEntry = defineRoute("/records", { version: text });

/** Missing and malformed scope values use all-time. */
export const readRecordScope = (value: string | null | undefined): string =>
  value != null && (/^[a-z][a-z0-9_-]{0,63}$/.test(value) || isReleaseNumber(value))
    ? value
    : "all_time";

export const recordDetail = defineDynamicRoute(
  "/records/:edition/:id",
  { version: text },
  ({ recordScope }, { edition }) =>
    recordScope?.edition.toLowerCase() === edition && recordScope.scope !== "all_time"
      ? { version: recordScope.scope }
      : {},
);
const openingRecord = defineDynamicRoute(
  "/records/:edition/at/:opening",
  {
    door_type: filterFields.door_type,
    pattern: repeated,
    restriction: repeated,
    criterion: oneOf(["smallest", "fastest", "first", "fastest_smallest", "smallest_fastest"]),
    version: text,
  },
  ({ recordScope }, { edition }) =>
    recordScope?.edition.toLowerCase() === edition && recordScope.scope !== "all_time"
      ? { version: recordScope.scope }
      : {},
);
const multiSizeRecord = defineDynamicRoute("/records/:edition/spans/:id");
const recordReport = defineDynamicRoute("/records/:edition/:id/report");
export const RECORD_KINDS = ["all", ...BUILD_KINDS] as const;
type RecordsKind = (typeof RECORD_KINDS)[number];
const changes = defineDynamicRoute("/records/:edition/changes", {
  kind: oneOf(RECORD_KINDS),
  version: scalar(readRecordScope),
});
const releases = defineDynamicRoute("/records/:edition/releases", { page: integer, version: text });

export function recordDetailRoute(edition: Edition, id: number | string, slug = "") {
  return recordDetail({
    edition: edition.toLowerCase(),
    id: slug === "" ? id : `${id}-${slug}`,
  });
}

/** The page of a door record at any opening, such as `5x3`, whether or not Squid keeps it. */
export const openingRecordRoute = (edition: Edition, opening: string) =>
  openingRecord({ edition: edition.toLowerCase(), opening });

export const multiSizeRecordRoute = (edition: Edition, id: number, slug: string) =>
  multiSizeRecord({ edition: edition.toLowerCase(), id: slug === "" ? id : `${id}-${slug}` });

export const recordReportRoute = (edition: Edition, id: number, slug: string) =>
  recordReport({ edition: edition.toLowerCase(), id: slug === "" ? id : `${id}-${slug}` });

/** Offer every release with current results, each listing the records at that release. */
export function recordReleaseChoices(url: URL, { edition, releases }: RecordEditionReleases) {
  return releases.map((release) => ({
    release,
    href: scopeHref(url, edition, releaseNumber(release)),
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
    query: { page: null, version: keepScope ? undefined : null },
  });
}

/** The edition a path segment names, or undefined for any other segment. */
export const readEdition = (segment: string | undefined): Edition | undefined =>
  EDITIONS.find((edition) => edition.toLowerCase() === segment);

/** Criteria in column order: the headline measurements first, compound ones last. */
export const CRITERION_COLUMNS = [
  "smallest",
  "fastest",
  "first",
  "fastest_smallest",
  "smallest_fastest",
  "frontier",
] as const satisfies readonly RecordCriterion[];

/**
 * Ways to show the listing: `series` is cards of one criterion's records by size under each
 * pattern; `table` is a table with every criterion side by side for each category.
 */
const RECORD_VIEWS = ["series", "table"] as const;

export type RecordsState = CatalogueFilters & {
  edition: Edition;
  kind: RecordsKind;
  scope: string;
  /** Always `table` for every kind together, since series compare one kind's sizes. */
  view: (typeof RECORD_VIEWS)[number];
  /**
   * Criteria to list, in column order; empty lists every criterion. The series view always
   * names exactly one, smallest unless the query picks another.
   */
  criteria: RecordCriterion[];
  q: string;
};

const listing = defineDynamicRoute(
  "/records/:edition",
  {
    ...filterFields,
    kind: oneOf(RECORD_KINDS),
    version: scalar(readRecordScope),
    view: oneOf(RECORD_VIEWS),
    criterion: repeatedCriteria,
    page: integer,
  },
  ({ recordScope }, { edition }) =>
    recordScope?.edition.toLowerCase() === edition
      ? { version: recordScope.scope === "all_time" ? null : recordScope.scope }
      : {},
);

function repeatedCriteria(params: URLSearchParams, key: string): readonly RecordCriterion[] {
  const values = repeated(params, key);
  return CRITERION_COLUMNS.filter((criterion) => values.includes(criterion));
}

/** The edition's latest record changes. */
export const changesRoute = (edition: Edition) => changes({ edition: edition.toLowerCase() });

/** The records listing of one edition. */
export const recordsRoute = (edition: Edition) => listing({ edition: edition.toLowerCase() });

/** Searches look for particular builds, so they reach every restriction unless some are picked. */
const searches = ({ q, creators, tags }: Pick<RecordsState, "q" | "creators" | "tags">) =>
  q !== "" || creators.length > 0 || tags.length > 0;

/**
 * Restrictions as the listing's query fields. The defaults need no fields, so matching
 * all of no restrictions, which lists everything, is spelled out.
 */
export function restrictionQuery(
  filters: Pick<RecordsState, "restrictions" | "restrictionMatch">,
  within: Pick<RecordsState, "q" | "creators" | "tags"> = { q: "", creators: [], tags: [] },
) {
  const { restrictions, restrictionMatch } = filters;
  const implied = searches(within)
    ? restrictions.length === 0 && restrictionMatch === "all"
    : isDefaultRestrictions(filters);
  if (implied) return { restriction: null, restriction_match: null };
  return {
    restriction: restrictions,
    restriction_match:
      restrictionMatch === "all" && restrictions.length > 0 ? null : restrictionMatch,
  };
}

/** A deliberate change to the default restrictions can also widen the listing. */
export const hasRecordFilters = (state: RecordsState): boolean =>
  restrictionQuery(state, state).restriction !== null ||
  hasFilters({ ...state, restrictions: [], restrictionMatch: "all" });

export function readRecordsState(edition: Edition, params: URLSearchParams): RecordsState {
  const query = recordsRoute(edition).read(params);
  const kind = query.kind ?? "door";
  const view = kind === "all" ? "table" : (query.view ?? "series");
  const filters = readCatalogueFilters(query, kind);
  const picked = query.restriction.length > 0 || query.restriction_match !== undefined;
  const restrictions = picked
    ? {
        restrictions: filters.restrictions,
        restrictionMatch: filters.restrictionMatch,
      }
    : searches({ ...filters, q: query.q })
      ? { restrictions: [], restrictionMatch: "all" as const }
      : { restrictions: [...DEFAULT_RESTRICTIONS], restrictionMatch: "exact" as const };
  return {
    ...filters,
    ...restrictions,
    edition,
    kind,
    scope: query.version,
    view,
    criteria: view === "series" ? [query.criterion[0] ?? "smallest"] : [...query.criterion],
    q: query.q,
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
