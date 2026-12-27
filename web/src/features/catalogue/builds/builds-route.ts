import type { BuildCategory, BuildKind, BuildListSort } from "@/generated/types.gen";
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

/** Orders the builds page offers. Relevance needs a search, and is the default with one. */
export const BUILD_SORTS = [
  "relevance",
  "newest",
  "oldest",
  "fastest",
  "smallest",
  "updated",
  "title",
  "id",
] as const;
export type BuildSort = (typeof BUILD_SORTS)[number];

/** The API's name for each order. */
export const API_SORTS = {
  relevance: "relevance",
  newest: "newest",
  oldest: "oldest",
  fastest: "fastest_open",
  smallest: "smallest_volume",
  updated: "updated",
  title: "title",
  id: "id",
} as const satisfies Record<BuildSort, BuildListSort>;

export const defaultSort = (q: string): BuildSort => (q === "" ? "newest" : "relevance");

const EDITIONS = ["Java", "Bedrock"] as const;

export type BuildsState = CatalogueFilters & {
  q: string;
  /** A release number, such as 1.21.5. */
  version?: string;
  edition?: (typeof EDITIONS)[number];
  /** Null lists every kind, including builds filed as other. */
  kind: BuildKind | null;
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

const CATEGORIES = {
  door: "Door",
  entrance: "Entrance",
  extender: "Extender",
  utility: "Utility",
} as const satisfies Record<BuildKind, BuildCategory>;

const KINDS = Object.fromEntries(
  Object.entries(CATEGORIES).map(([kind, category]) => [category, kind]),
) as Partial<Record<BuildCategory, BuildKind>>;
export const buildKind = (category: BuildCategory): BuildKind | undefined => KINDS[category];

/**
 * The listing named by the query: every build for missing or unknown values, newest first or by
 * relevance to the search.
 */
export function readBuildsState(params: URLSearchParams): BuildsState {
  const query = buildsRoute.read(params);
  return {
    kind: query.kind ?? null,
    ...readCatalogueFilters(query, query.kind ?? null),
    q: query.q,
    edition: fromLowercase(EDITIONS, query.edition),
    version: query.version,
    sort:
      query.sort === undefined || (query.sort === "relevance" && query.q === "")
        ? defaultSort(query.q)
        : query.sort,
  };
}

/** The `/v1/builds` filters and order for `state`. */
export function buildsQuery(state: BuildsState) {
  return {
    category: state.kind === null ? undefined : [CATEGORIES[state.kind]],
    ...catalogueFilterQuery(state),
    q: state.q === "" ? undefined : state.q,
    edition: state.edition,
    version: state.version,
    sort: API_SORTS[state.sort],
  };
}
