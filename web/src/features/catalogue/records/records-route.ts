import {
  BUILD_KINDS,
  catalogueFilterQuery,
  filterFields,
  readCatalogueFilters,
  type CatalogueFilters,
} from "@/features/catalogue/filters/catalogue-filters";
import type {
  RecordListSort,
  RecordCriterion,
  RecordEditionReleases,
  RecordView,
} from "@/generated/types.gen";
import { integer, oneOf, repeated, scalar, text } from "@/navigation/query";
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
