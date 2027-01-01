import type { SavedFilterDetail } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { unprefixedPath } from "@/locales/locale";
import { buildsHref, buildsRoute, readBuildsState } from "@/features/catalogue/builds/builds-route";
import {
  readEdition,
  readRecordsState,
  recordsHref,
  recordsRoute,
} from "@/features/catalogue/records/records-route";

/** The filters, scope and order of one listing: what its page reads from its address. */
export type ListingFilter = SavedFilterDetail["filter"];

export const listingLabel = (listing: ListingFilter["listing"]): string =>
  listing === "builds" ? m.navBuilds() : m.navRecords();

/** The filters of the listing at `href`, or null for any other page. */
export function readListing(href: string): ListingFilter | null {
  const url = new URL(href, "https://catalogue.invalid");
  const path = unprefixedPath(url.pathname);
  if (path === buildsRoute.path) return readBuildsState(url.searchParams);
  const edition = readEdition(/^\/records\/([^/]+)$/.exec(path)?.[1]);
  return edition === undefined ? null : readRecordsState(edition, url.searchParams);
}

/** The listing with a filter applied. Equal filters have equal addresses. */
export const listingHref = (filter: ListingFilter): string =>
  filter.listing === "builds" ? buildsHref(filter) : recordsHref(filter);

/** Whether the listing is as it first opens, leaving nothing worth saving. */
export const isUnfiltered = (filter: ListingFilter): boolean =>
  listingHref(filter) === (filter.listing === "builds" ? buildsRoute : recordsRoute("Java")).href();
