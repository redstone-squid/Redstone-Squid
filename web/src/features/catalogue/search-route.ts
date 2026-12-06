import type { SearchScope } from "@/generated/types.gen";
import { integer, oneOf, trimmedText } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";

/** The scopes the search page offers as tabs, in tab order. */
export const SEARCH_SCOPES = ["all", "builds", "records"] as const satisfies readonly SearchScope[];
export type SearchPageScope = (typeof SEARCH_SCOPES)[number];

export const searchRoute = defineRoute("/search", {
  q: trimmedText,
  scope: oneOf(SEARCH_SCOPES),
  page: integer,
});

export const searchHelpRoute = defineRoute("/search/help");

/** The scope named by `?scope=`, falling back to all for missing or unknown values. */
export function readSearchState(source: URL | URLSearchParams) {
  const { q, scope = "all" } = searchRoute.read(source);
  return { q, scope };
}
