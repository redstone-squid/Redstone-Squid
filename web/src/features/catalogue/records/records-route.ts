import { xor } from "es-toolkit";
import {
  BUILD_KINDS,
  catalogueFilterQuery,
  filterFields,
  kindTab,
  narrows,
  readCatalogueFilters,
  unless,
  writeCatalogueFilters,
  type CatalogueFilters,
} from "@/features/catalogue/filters/catalogue-filters";
import { assumedRestrictions } from "@/features/catalogue/filters/restriction-names";
import type {
  RecordCriterion,
  RecordEditionReleases,
  RecordListSort,
  RecordsFilter,
} from "@/generated/types.gen";
import { isReleaseNumber, releaseNumber } from "@/features/catalogue/releases";
import { EDITIONS } from "@/navigation/records";
import { integer, oneOf, repeated, scalar, text } from "@/navigation/query";
import { defineDynamicRoute, defineRoute } from "@/navigation/route";

export type Edition = (typeof EDITIONS)[number];
export type { RecordScope } from "@/navigation/records";

export const recordsEntry = defineRoute("/records", { version: text });

/** Missing and malformed scope values use all-time. */
export const readRecordScope = (value: string | null | undefined): string =>
  value != null && (/^[a-z][a-z0-9_-]{0,63}$/.test(value) || isReleaseNumber(value))
    ? value
    : "all_time";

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
export type RecordsKind = (typeof RECORD_KINDS)[number];

const changes = defineDynamicRoute("/records/:edition/changes", {
  kind: oneOf(RECORD_KINDS),
  version: scalar(readRecordScope),
});
const releases = defineDynamicRoute("/records/:edition/releases", { page: integer, version: text });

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

/** The orders the records page offers, by their names in its address. */
const SORTS = {
  catalogue: "catalogue",
  changed: "recently_changed",
} as const satisfies Record<string, RecordListSort>;
type RecordSort = (typeof SORTS)[keyof typeof SORTS];

/**
 * The filters in the records page's address, in an order the page offers.
 *
 * `view` is `series` for cards of one criterion's records, by size under each pattern, or `grid`
 * for a table with every criterion side by side. The All tab always has the grid, since a series
 * belongs to one kind. `record_criteria` are in column order, and empty lists every criterion. A
 * series always names exactly one, smallest unless the query picks another.
 */
export type RecordsState = RecordsFilter & { sort: RecordSort };

const listing = defineDynamicRoute(
  "/records/:edition",
  {
    ...filterFields,
    kind: oneOf(RECORD_KINDS),
    version: scalar(readRecordScope),
    view: oneOf(["series", "table"]),
    criterion: repeatedCriteria,
    sort: oneOf(["catalogue", "changed"]),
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

type Restricting = Pick<
  CatalogueFilters,
  "kind" | "q" | "creators" | "tags" | "restrictions" | "restriction_match"
>;

/**
 * The restrictions a listing has until some are picked. Searches look for particular builds, so
 * they reach every restriction.
 */
function unpicked({
  kind,
  q,
  creators,
  tags,
}: Omit<Restricting, "restrictions" | "restriction_match">) {
  const searches = q !== "" || creators.length > 0 || tags.length > 0;
  const assumed = searches ? [] : assumedRestrictions(kind);
  return {
    restrictions: [...assumed],
    restriction_match: assumed.length > 0 ? ("exact" as const) : ("all" as const),
  };
}

/**
 * Restrictions as the listing's query fields. Those it has anyway need no fields, so a door
 * listing of every restriction, which matches all of none, is spelled out.
 */
export function restrictionQuery(filters: Restricting) {
  const { restrictions, restriction_match } = filters;
  const usual = unpicked(filters);
  if (
    restriction_match === usual.restriction_match &&
    xor(restrictions, usual.restrictions).length === 0
  )
    return { restriction: null, restriction_match: null };
  return {
    restriction: restrictions,
    restriction_match:
      restriction_match === "all" && restrictions.length > 0 ? null : restriction_match,
  };
}

const writeFilters = (filters: CatalogueFilters) => ({
  ...writeCatalogueFilters(filters),
  ...restrictionQuery({ ...filters, restrictions: filters.restrictions.toSorted() }),
});

/** Whether any filter is set. Deliberately listing every restriction counts as one. */
export const hasRecordFilters = (state: RecordsState): boolean => narrows(writeFilters(state));

export function readRecordsState(edition: Edition, params: URLSearchParams): RecordsState {
  const query = recordsRoute(edition).read(params);
  const kind = query.kind ?? "door";
  const filters = readCatalogueFilters(query, kind === "all" ? null : kind);
  const view = kind === "all" || query.view === "table" ? "grid" : "series";
  const picked = query.restriction.length > 0 || query.restriction_match !== undefined;
  return {
    listing: "records",
    ...filters,
    ...(!picked && unpicked(filters)),
    edition,
    version: query.version,
    record_criteria: view === "series" ? [query.criterion[0] ?? "smallest"] : [...query.criterion],
    view,
    sort: SORTS[query.sort ?? "catalogue"],
  };
}

/** The records page with a filter applied. Equal filters have equal addresses. */
export function recordsHref(filter: RecordsFilter): string {
  const kind = kindTab(filter.kind) ?? "all";
  const series = kind !== "all" && filter.view === "series";
  const criteria = CRITERION_COLUMNS.filter((each) => filter.record_criteria.includes(each));
  return recordsRoute(filter.edition).href({
    query: {
      kind: unless(kind, "door"),
      version: unless(filter.version, "all_time"),
      ...writeFilters(filter),
      view: series || kind === "all" ? null : "table",
      criterion: series ? (criteria[0] === "smallest" ? null : criteria.slice(0, 1)) : criteria,
      sort: filter.sort === SORTS.changed ? "changed" : null,
    },
  });
}

/** The records API's filter parameters for `state`, as `/categories` and `/choices` take them. */
export function recordsFilterQuery(state: RecordsState) {
  return {
    ...catalogueFilterQuery(state),
    edition: state.edition,
    version: state.version,
    build_kind: state.kind === null ? undefined : [state.kind],
    criterion: state.record_criteria.length > 0 ? state.record_criteria : undefined,
  };
}
