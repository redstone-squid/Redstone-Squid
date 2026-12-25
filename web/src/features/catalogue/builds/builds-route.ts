import type { BuildCategory, BuildKind, BuildListSort } from "@/generated/types.gen";
import { integer, oneOf } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";
import {
  BUILD_KINDS,
  catalogueFilterQuery,
  filterFields,
  readCatalogueFilters,
  type CatalogueFilters,
} from "@/features/catalogue/filters/catalogue-filters";

/** Orders the builds page offers, default first. */
export const BUILD_SORTS = [
  "newest",
  "fastest_open",
  "smallest_volume",
  "updated",
] as const satisfies readonly BuildListSort[];
export type BuildSort = (typeof BUILD_SORTS)[number];

export type BuildsState = CatalogueFilters & {
  q: string;
  version?: number;
  edition?: "Java" | "Bedrock";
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
  version: integer,
  edition: oneOf(["Java", "Bedrock"]),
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

/** The listing named by the query: every build, newest first, for missing or unknown values. */
export function readBuildsState(params: URLSearchParams): BuildsState {
  const query = buildsRoute.read(params);
  return {
    kind: query.kind ?? null,
    ...readCatalogueFilters(query, query.kind ?? null),
    q: query.q,
    edition: query.edition,
    version: query.version !== undefined && query.version > 0 ? query.version : undefined,
    sort: query.sort ?? "newest",
  };
}

/** The `/v1/builds` filters and order for `state`. */
export function buildsQuery(state: BuildsState) {
  return {
    category: state.kind === null ? undefined : [CATEGORIES[state.kind]],
    ...catalogueFilterQuery(state),
    q: state.q === "" ? undefined : state.q,
    edition: state.edition,
    version_id: state.version === undefined ? undefined : [state.version],
    sort: state.sort,
  };
}
