import type { SearchScope } from "@/generated/types.gen";
import { Route } from "@/navigation/route";

/** The scopes the search page offers as tabs, in tab order. */
export const SEARCH_SCOPES = ["all", "builds", "records"] as const satisfies readonly SearchScope[];
export type SearchPageScope = (typeof SEARCH_SCOPES)[number];

export const searchRoute = new Route<{ q: string; scope: SearchPageScope; page: number }>(
  "/search",
);

/** The scope named by `?scope=`, falling back to all for missing or unknown values. */
export function readSearchScope(params: URLSearchParams): SearchPageScope {
  const scope = params.get("scope");
  return SEARCH_SCOPES.find((candidate) => candidate === scope) ?? "all";
}
