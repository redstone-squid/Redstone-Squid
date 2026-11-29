import type { BuildCategory, BuildKind, BuildListSort, OpeningShape } from "@/generated/types.gen";
import { Route } from "@/navigation/route";
import { ANY_DOOR_SIZE, doorSizeQuery, readDoorSize, type DoorSize } from "./door-size";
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
  /** Door openings to list; any size for other kinds. */
  size: DoorSize;
  /** Tag slugs a build must all carry. */
  tags: string[];
  sort: BuildSort;
};

export const buildsRoute = new Route<{
  kind: BuildKind;
  min_width: number;
  max_width: number;
  min_height: number;
  max_height: number;
  min_depth: number;
  max_depth: number;
  shape: OpeningShape;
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
    size: kind === "door" ? readDoorSize(params) : ANY_DOOR_SIZE,
    tags: params.getAll("tag").filter((tag) => tag !== ""),
    sort: BUILD_SORTS.find((sort) => sort === params.get("sort")) ?? "newest",
  };
}

/** The `/v1/builds` filters and order for `state`. */
export function buildsQuery(state: BuildsState) {
  return {
    category: state.kind === null ? undefined : [CATEGORIES[state.kind]],
    ...doorSizeQuery(state.size),
    tag_slug: state.tags.length > 0 ? state.tags : undefined,
    sort: state.sort,
  };
}

function rangeClause(field: string, min: number | null, max: number | null): string | null {
  if (min !== null && min === max) return `${field}:${String(min)}`;
  if (min !== null && max !== null) return `${field}:[${String(min)} TO ${String(max)}]`;
  if (min !== null) return `${field}:>=${String(min)}`;
  if (max !== null) return `${field}:<=${String(max)}`;
  return null;
}

/**
 * The same builds as a search query, so "Search these" carries the filters into the query
 * language. Search matches tags by name, so `tagNames` maps the chosen slugs to names. Null
 * when the query language cannot say it: it has no opening shape field.
 */
export function buildsSearchQuery(
  state: BuildsState,
  tagNames: Record<string, string>,
): string | null {
  if (state.size.shape !== null) return null;
  const { size } = state;
  return [
    state.kind === null ? null : `kind:${state.kind}`,
    rangeClause("door_width", size.min_width, size.max_width),
    rangeClause("door_height", size.min_height, size.max_height),
    rangeClause("door_depth", size.min_depth, size.max_depth),
    ...state.tags.map((tag) => `tag:"${tagNames[tag] ?? tag}"`),
  ]
    .filter((clause) => clause !== null)
    .join(" ");
}
