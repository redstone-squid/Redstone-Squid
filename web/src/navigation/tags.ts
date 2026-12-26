import { trimmedText } from "./query";
import { defineDynamicRoute, defineRoute } from "./route";

/** A summary of the door rules. */
export const rulesRoute = defineRoute("/rules");
export const patternsRoute = defineRoute("/patterns", { q: trimmedText });
export const patternRoute = defineDynamicRoute("/patterns/:slug");
export const restrictionsRoute = defineRoute("/restrictions", { q: trimmedText });
export const restrictionRoute = defineDynamicRoute("/restrictions/:slug");
export const tagsRoute = defineRoute("/tags", { q: trimmedText });
/** Any tag by slug. It redirects to the page for the tag's kind, so stored links never go stale. */
export const tagRoute = defineDynamicRoute("/tags/:slug");

/** The page for an official pattern or restriction, or null for a community tag, which has none. */
export function officialTagRoute(tag: { kind: string; slug: string }) {
  if (tag.kind === "pattern") return patternRoute({ slug: tag.slug });
  if (tag.kind === "restriction") return restrictionRoute({ slug: tag.slug });
  return null;
}

/**
 * The published door rules. They are a Google Doc, whose heading links use generated IDs, so a
 * tag's `rules_anchor` section can't be linked and every link opens the top.
 */
export const DOOR_RULES_URL =
  "https://docs.google.com/document/d/1kDNXIvQ8uAMU5qRFXIk6nLxbVliIjcMu1MjHjLJrRH4/";
