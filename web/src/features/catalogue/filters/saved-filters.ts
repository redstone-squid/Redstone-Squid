import type { SavedFilterDetail } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { unprefixedPath } from "@/locales/locale";
import {
  buildsRoute,
  readBuildsState,
  type BuildsState,
} from "@/features/catalogue/builds/builds-route";
import { MEASUREMENTS, type Bound, type CatalogueFilters } from "./catalogue-filters";
import {
  readEdition,
  readRecordsState,
  recordsRoute,
  restrictionQuery,
  type RecordsState,
} from "@/features/catalogue/records/records-route";

/** The filters, scope and order of one listing, as the account stores them. */
export type ListingFilter = SavedFilterDetail["filter"];
type BuildsFilter = Extract<ListingFilter, { listing: "builds" }>;
type RecordsFilter = Extract<ListingFilter, { listing: "records" }>;

export const listingLabel = (listing: ListingFilter["listing"]): string =>
  listing === "builds" ? m.navBuilds() : m.navRecords();

function sharedFilter(state: CatalogueFilters) {
  return {
    opening: state.opening,
    door_orientation: state.doorType,
    extender_direction: state.direction,
    patterns: state.patterns,
    pattern_match: state.patternMatch,
    restrictions: state.restrictions,
    restriction_match: state.restrictionMatch,
    tags: state.tags,
    creators: state.creators.map(Number),
    creator_match: state.creatorMatch,
    measurements: MEASUREMENTS.map((measurement) => ({
      measurement,
      min: state.measurements[`${measurement}_min`] ?? null,
      max: state.measurements[`${measurement}_max`] ?? null,
    })).filter(({ min, max }) => min !== null || max !== null),
  };
}

export function buildsFilter(state: BuildsState): BuildsFilter {
  return {
    listing: "builds",
    ...sharedFilter(state),
    q: state.q,
    kind: state.kind,
    edition: state.edition ?? null,
    version_id: state.version ?? null,
    sort: state.sort,
  };
}

export function recordsFilter(state: RecordsState): RecordsFilter {
  return {
    listing: "records",
    ...sharedFilter(state),
    q: state.q,
    kind: state.kind === "all" ? null : state.kind,
    edition: state.edition,
    version: state.scope,
    record_criteria: state.criteria,
    view: state.view,
    sort: "catalogue",
  };
}

/** The filters of the listing at `href`, or null for any other page. */
export function readListing(href: string): ListingFilter | null {
  const url = new URL(href, "https://catalogue.invalid");
  const path = unprefixedPath(url.pathname);
  if (path === buildsRoute.path) return buildsFilter(readBuildsState(url.searchParams));
  const edition = readEdition(/^\/records\/([^/]+)$/.exec(path)?.[1]);
  return edition === undefined ? null : recordsFilter(readRecordsState(edition, url.searchParams));
}

const unless = <T>(value: T, usual: T): T | null => (value === usual ? null : value);

/** The listing with a filter applied. Equal filters have equal addresses. */
export function listingHref(filter: ListingFilter): string {
  const bounds: Partial<Record<Bound, number>> = {};
  for (const { measurement, min, max } of filter.measurements) {
    if (min != null) bounds[`${measurement}_min`] = min;
    if (max != null) bounds[`${measurement}_max`] = max;
  }
  const shared = {
    q: unless(filter.q, ""),
    opening: unless(filter.opening, ""),
    door_type: filter.door_orientation,
    direction: filter.extender_direction,
    pattern: filter.patterns,
    pattern_match: filter.pattern_match === "any" ? null : filter.pattern_match,
    restriction: filter.restrictions,
    restriction_match: filter.restriction_match === "all" ? null : filter.restriction_match,
    tag: filter.tags,
    creator: filter.creators.map(String),
    creator_match: filter.creator_match === "any" ? null : filter.creator_match,
    ...bounds,
  };
  if (filter.listing === "builds")
    return buildsRoute.href({
      query: {
        kind: filter.kind,
        edition: filter.edition,
        version: filter.version_id,
        ...shared,
        sort: buildSort(filter.sort),
      },
    });
  const kind = filter.kind ?? "all";
  const series = kind !== "all" && filter.view === "series";
  return recordsRoute(filter.edition).href({
    query: {
      kind: unless(kind, "door"),
      scope: unless(filter.version, "all_time"),
      ...shared,
      ...restrictionQuery(
        { restrictions: filter.restrictions, restrictionMatch: filter.restriction_match },
        { q: filter.q, creators: shared.creator, tags: filter.tags },
      ),
      view: series || kind === "all" ? null : "grid",
      criterion: series && filter.record_criteria[0] === "smallest" ? null : filter.record_criteria,
    },
  });
}

/** The page's own orders; newest first is its default. */
const buildSort = (sort: BuildsFilter["sort"]) =>
  sort === "fastest_open" || sort === "smallest_volume" || sort === "updated" ? sort : null;

/** Whether the listing is as it first opens, leaving nothing worth saving. */
export const isUnfiltered = (filter: ListingFilter): boolean =>
  listingHref(filter) === (filter.listing === "builds" ? buildsRoute : recordsRoute("Java")).href();
