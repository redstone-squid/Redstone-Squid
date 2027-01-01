import { invert } from "es-toolkit";
import type { BuildKind, BuildListSort, BuildsFilter } from "@/generated/types.gen";
import { isReleaseNumber } from "@/features/catalogue/releases";
import { fromLowercase, integer, lowercase, oneOf, scalar } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";
import {
  BUILD_KINDS,
  catalogueFilterQuery,
  filterFields,
  kindTab,
  readCatalogueFilters,
  writeCatalogueFilters,
} from "@/features/catalogue/filters/catalogue-filters";

/** The orders the builds page offers, by their names in its address. */
const SORTS = {
  relevance: "relevance",
  newest: "newest",
  oldest: "oldest",
  updated: "updated",
  smallest: "smallest_volume",
  fastest: "fastest_open",
  fastest_closing: "fastest_close",
  longest: "longest_extension",
  fastest_extension: "fastest_extension",
  fastest_flight: "fastest_flight",
  smallest_pinhole: "smallest_pinhole",
  fewest_pistons: "fewest_pistons",
  title: "title",
} as const satisfies Record<string, BuildListSort>;
const SORT_NAMES = invert(SORTS);
export type BuildSort = keyof typeof SORT_NAMES;

/** Orders by what only some kinds of build have measured. */
const KIND_SORTS: Partial<Record<BuildKind, readonly BuildSort[]>> = {
  door: ["fastest_open", "fastest_close"],
  entrance: ["fastest_open", "fastest_close"],
  extender: ["longest_extension", "fastest_extension"],
  flying_machine: ["fastest_flight", "smallest_pinhole", "fewest_pistons"],
};
const OWN_SORTS = new Set(Object.values(KIND_SORTS).flat());

/** The orders a listing of `kind` offers. Relevance needs a search, and is the default with one. */
export const sortsFor = (kind: BuildKind | null, q: string): BuildSort[] =>
  Object.values(SORTS).filter((sort) => {
    if (sort === "relevance") return q !== "";
    return !OWN_SORTS.has(sort) || (kind !== null && KIND_SORTS[kind]?.includes(sort) === true);
  });

const defaultSort = (q: string): BuildSort => (q === "" ? "newest" : "relevance");

/** The order's name in the address, or null for the default and for one the listing lacks. */
export function sortName({ kind, q, sort }: Pick<BuildsFilter, "kind" | "q" | "sort">) {
  const offered = sortsFor(kind, q).find((each) => each === sort) ?? defaultSort(q);
  return offered === defaultSort(q) ? null : SORT_NAMES[offered];
}

const EDITIONS = ["Java", "Bedrock"] as const;

/** The filters in the builds page's address, in an order the page offers. */
export type BuildsState = BuildsFilter & { sort: BuildSort };

/** How a list of builds shows them. Cards are the default and leave `view` out of the URL. */
export type BuildView = "cards" | "table";

/** The query of a build listing, on `/builds` or a creator's page. */
export const buildsFields = {
  kind: oneOf(BUILD_KINDS),
  ...filterFields,
  version: scalar((value) => (value !== undefined && isReleaseNumber(value) ? value : undefined)),
  edition: oneOf(EDITIONS.map(lowercase)),
  sort: oneOf(Object.values(SORT_NAMES)),
  page: integer,
};

export const buildsRoute = defineRoute("/builds", buildsFields);

/**
 * The listing named by the query: every build for missing or unknown values, newest first or by
 * relevance to the search.
 */
export function readBuildsState(params: URLSearchParams): BuildsState {
  const query = buildsRoute.read(params);
  const filters = readCatalogueFilters(query, query.kind ?? null);
  const sort = query.sort === undefined ? undefined : SORTS[query.sort];
  return {
    listing: "builds",
    ...filters,
    edition: fromLowercase(EDITIONS, query.edition) ?? null,
    version: query.version ?? null,
    sort: sortsFor(filters.kind, filters.q).find((each) => each === sort) ?? defaultSort(filters.q),
  };
}

/** The builds page with a filter applied. Equal filters have equal addresses. */
export const buildsHref = (filter: BuildsFilter): string =>
  buildsRoute.href({
    query: {
      kind: kindTab(filter.kind),
      edition: filter.edition === null ? null : lowercase(filter.edition),
      version: filter.version,
      ...writeCatalogueFilters(filter),
      sort: sortName(filter),
    },
  });

/** The `/v1/builds` filters and order for a listing. */
export function buildsQuery(filter: BuildsFilter) {
  return {
    category: filter.kind === null ? undefined : [filter.kind],
    ...catalogueFilterQuery(filter),
    q: filter.q === "" ? undefined : filter.q,
    edition: filter.edition ?? undefined,
    version: filter.version ?? undefined,
    sort: filter.sort,
  };
}
