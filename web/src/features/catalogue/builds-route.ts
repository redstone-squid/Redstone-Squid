import type { BuildCategory, BuildKind, BuildListSort } from "@/generated/types.gen";
import { Route } from "@/navigation/route";
import { openingSearchClauses, readOpening } from "./door-opening";
import { BUILD_KINDS } from "./records-route";

/** Orders the builds page offers, default first. */
export const BUILD_SORTS = [
  "newest",
  "fastest_open",
  "smallest_volume",
  "updated",
] as const satisfies readonly BuildListSort[];
export type BuildSort = (typeof BUILD_SORTS)[number];

export type BuildsState = {
  /** Null lists every kind, including builds filed as other. */
  kind: BuildKind | null;
  /** The door opening expression to list, such as `3x3`; empty for any, and for other kinds. */
  opening: string;
  /** Tag slugs a build must all carry. */
  tags: string[];
  sort: BuildSort;
};

export const buildsRoute = new Route<{
  kind: BuildKind;
  opening: string;
  tag: readonly string[];
  sort: BuildSort;
  page: number;
}>("/builds");

const CATEGORIES = {
  door: "Door",
  entrance: "Entrance",
  extender: "Extender",
  utility: "Utility",
} as const satisfies Record<BuildKind, BuildCategory>;

/** The listing named by the query: every build, newest first, for missing or unknown values. */
export function readBuildsState(params: URLSearchParams): BuildsState {
  const kind = BUILD_KINDS.find((candidate) => candidate === params.get("kind")) ?? null;
  return {
    kind,
    opening: kind === "door" ? readOpening(params) : "",
    tags: params.getAll("tag").filter((tag) => tag !== ""),
    sort: BUILD_SORTS.find((sort) => sort === params.get("sort")) ?? "newest",
  };
}

/** The `/v1/builds` filters and order for `state`. */
export function buildsQuery(state: BuildsState) {
  return {
    category: state.kind === null ? undefined : [CATEGORIES[state.kind]],
    opening: state.opening === "" ? undefined : state.opening,
    tag_slug: state.tags.length > 0 ? state.tags : undefined,
    sort: state.sort,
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
  const opening = state.opening === "" ? [] : openingSearchClauses(state.opening);
  if (opening === null) return null;
  return [
    ...(state.kind === null ? [] : [`kind:${state.kind}`]),
    ...opening,
    ...state.tags.map((tag) => `tag:"${tagNames[tag] ?? tag}"`),
  ].join(" ");
}
