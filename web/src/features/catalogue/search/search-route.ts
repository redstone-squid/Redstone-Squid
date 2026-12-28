import type { SearchScope } from "@/generated/types.gen";
import { integer, oneOf, trimmedText } from "@/navigation/query";
import { defineRoute } from "@/navigation/route";

/** The scopes the search page offers as tabs, in tab order. */
export const SEARCH_SCOPES = ["all", "builds", "records"] as const satisfies readonly SearchScope[];
export type SearchPageScope = (typeof SEARCH_SCOPES)[number];

export const searchRoute = defineRoute("/search", {
  q: trimmedText,
  type: oneOf(SEARCH_SCOPES),
  /** A record such as `span:12`, to list only it and its variants. */
  variants: trimmedText,
  page: integer,
});

/** The scope named by `?type=`, falling back to all for missing or unknown values. */
export function readSearchState(source: URL | URLSearchParams) {
  const { q, type: scope = "all", variants } = searchRoute.read(source);
  return { q, scope, variants };
}
