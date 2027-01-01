import type { BuildListSort } from "@/generated/types.gen";
import { isReleaseNumber } from "@/features/catalogue/releases";
import { fromLowercase, integer, lowercase, oneOf, scalar } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";
import {
  BUILD_KINDS,
  catalogueFilterQuery,
  filterFields,
  readCatalogueFilters,
  type CatalogueFilters,
} from "@/features/catalogue/filters/catalogue-filters";

/** The API's name for each order the builds page offers. */
export const API_SORTS = {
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
  title: "title",
} as const satisfies Record<string, BuildListSort>;
export type BuildSort = keyof typeof API_SORTS;
const BUILD_SORTS = Object.keys(API_SORTS) as BuildSort[];

/** Orders by what only some kinds of build have measured. */
const KIND_SORTS: Partial<Record<(typeof BUILD_KINDS)[number], readonly BuildSort[]>> = {
  door: ["fastest", "fastest_closing"],
  entrance: ["fastest", "fastest_closing"],
  extender: ["longest", "fastest_extension"],
  flying_machine: ["fastest_flight", "smallest_pinhole"],
};
const OWN_SORTS = new Set(Object.values(KIND_SORTS).flat());

/** The orders a listing of `kind` offers. Relevance needs a search, and is the default with one. */
export const sortsFor = (kind: BuildsState["kind"], q: string): BuildSort[] =>
  BUILD_SORTS.filter((sort) => {
    if (sort === "relevance") return q !== "";
    return !OWN_SORTS.has(sort) || (kind !== null && KIND_SORTS[kind]?.includes(sort) === true);
  });

export const defaultSort = (q: string): BuildSort => (q === "" ? "newest" : "relevance");

const EDITIONS = ["Java", "Bedrock"] as const;

export type BuildsState = CatalogueFilters & {
  q: string;
  /** A release number, such as 1.21.5. */
  version?: string;
  edition?: (typeof EDITIONS)[number];
  /** Null lists every kind, including builds filed as other. */
  kind: (typeof BUILD_KINDS)[number] | null;
  sort: BuildSort;
};

/** How a list of builds shows them. Cards are the default and leave `view` out of the URL. */
export type BuildView = "cards" | "table";

/** The query of a build listing, on `/builds` or a creator's page. */
export const buildsFields = {
  kind: oneOf(BUILD_KINDS),
  ...filterFields,
  version: scalar((value) => (value !== undefined && isReleaseNumber(value) ? value : undefined)),
  edition: oneOf(EDITIONS.map(lowercase)),
  sort: oneOf(BUILD_SORTS),
  page: integer,
};

export const buildsRoute = defineRoute("/builds", buildsFields);

/**
 * The listing named by the query: every build for missing or unknown values, newest first or by
 * relevance to the search.
 */
export function readBuildsState(params: URLSearchParams): BuildsState {
  const query = buildsRoute.read(params);
  const kind = query.kind ?? null;
  const sort = query.sort ?? defaultSort(query.q);
  return {
    kind,
    ...readCatalogueFilters(query, kind),
    q: query.q,
    edition: fromLowercase(EDITIONS, query.edition),
    version: query.version,
    sort: sortsFor(kind, query.q).includes(sort) ? sort : defaultSort(query.q),
  };
}

/** The `/v1/builds` filters and order for `state`. */
export function buildsQuery(state: BuildsState) {
  return {
    category: state.kind === null ? undefined : [state.kind],
    ...catalogueFilterQuery(state),
    q: state.q === "" ? undefined : state.q,
    edition: state.edition,
    version: state.version,
    sort: API_SORTS[state.sort],
  };
}
