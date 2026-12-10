import type {
  BuildCategory,
  BuildKind,
  BuildListSort,
  ContenderSearch,
} from "@/generated/types.gen";
import { integer, oneOf } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";
import { openingSearchClauses } from "./door-opening";
import {
  BUILD_KINDS,
  catalogueFilterQuery,
  filterFields,
  readCatalogueFilters,
  type CatalogueFilters,
} from "./records-route";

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

export const buildsRoute = defineRoute("/builds", {
  kind: oneOf(BUILD_KINDS),
  ...filterFields,
  version: integer,
  edition: oneOf(["Java", "Bedrock"]),
  sort: oneOf(BUILD_SORTS),
  page: integer,
});

const CATEGORIES = {
  door: "Door",
  entrance: "Entrance",
  extender: "Extender",
  utility: "Utility",
} as const satisfies Record<BuildKind, BuildCategory>;

const KINDS = Object.fromEntries(
  Object.entries(CATEGORIES).map(([kind, category]) => [category, kind]),
) as Partial<Record<BuildCategory, BuildKind>>;

/**
 * The builds listing for a record category's contenders, with each dimension as a filter the
 * visitor can remove.
 */
export function contendersHref(search: ContenderSearch): string {
  return buildsRoute.href({
    query: {
      kind: KINDS[search.category],
      opening: search.opening ?? undefined,
      door_type: search.door_orientation ?? undefined,
      direction: search.extender_direction ?? undefined,
      length_min: search.length ?? undefined,
      length_max: search.length ?? undefined,
      pattern: search.pattern_slug,
      pattern_match: search.pattern_match === "any" ? undefined : search.pattern_match,
      restriction: search.restriction_slug,
      edition: search.edition,
      version: search.version_id ?? undefined,
    },
  });
}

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
  return { ...buildsFilterQuery(state), sort: state.sort };
}

export function buildsFilterQuery(state: BuildsState) {
  return {
    category: state.kind === null ? undefined : [CATEGORIES[state.kind]],
    ...catalogueFilterQuery(state),
    q: state.q === "" ? undefined : state.q,
    edition: state.edition,
    version_id: state.version === undefined ? undefined : [state.version],
  };
}

/**
 * The same builds as a search query, so "Search these" carries the filters into the query
 * language. Search matches tags by name, so `tagNames` maps the chosen slugs to names. Null
 * when the query language cannot say it: it takes only exact openings.
 */
export function buildsSearchQuery(
  state: BuildsState,
  tagNames: Record<string, string>,
): string | null {
  if (
    state.version !== undefined ||
    state.q !== "" ||
    state.edition !== undefined ||
    state.doorType !== null ||
    state.direction !== null ||
    state.patterns.length > 0 ||
    state.restrictions.length > 0 ||
    state.creators.length > 0 ||
    state.restrictionMatch === "exact" ||
    Object.keys(state.measurements).length > 0
  )
    return null;
  const opening = state.opening === "" ? [] : openingSearchClauses(state.opening);
  if (opening === null) return null;
  return [
    ...(state.kind === null ? [] : [`kind:${state.kind}`]),
    ...opening,
    ...state.tags.map((tag) => `tag:"${tagNames[tag] ?? tag}"`),
  ].join(" ");
}
