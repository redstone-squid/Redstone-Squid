import type { CatalogueListing, SavedFilterDetail } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { buildsRoute } from "./builds-route";
import { readEdition, recordsRoute, type Edition } from "./records-route";

export const listingLabel = (listing: CatalogueListing): string =>
  listing === "builds" ? m.navBuilds() : m.navRecords();

/**
 * The query to save for the listing at `url`, or null when it is the listing as it first
 * opens. Records keep their edition in the path, so the query names it.
 */
export function savedQuery(url: URL, edition?: Edition): string | null {
  const query = (edition === undefined ? buildsRoute : recordsRoute(edition)).canonicalQuery(url);
  query.delete("page");
  if (edition === undefined) return query.size === 0 ? null : query.toString();
  if (query.size === 0 && edition === "Java") return null;
  query.set("edition", edition);
  query.sort();
  return query.toString();
}

/** The listing with a saved filter applied. */
export function savedFilterHref({
  listing,
  query,
}: Pick<SavedFilterDetail, "listing" | "query">): string {
  const source = new URL(`?${query}`, "https://catalogue.invalid");
  if (listing === "builds") return buildsRoute.from(source);
  const edition = readEdition(source.searchParams.get("edition")?.toLowerCase()) ?? "Java";
  source.searchParams.delete("edition");
  return recordsRoute(edition).from(source);
}
