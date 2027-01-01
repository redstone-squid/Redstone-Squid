import type { SavedFilterDetail } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { lowercase } from "@/navigation/query";
import { unprefixedPath } from "@/locales/locale";
import {
  API_SORTS,
  defaultSort,
  buildsRoute,
  readBuildsState,
  sortsFor,
  type BuildsState,
} from "@/features/catalogue/builds/builds-route";
import {
  kindTab,
  ATTACHMENTS,
  MEASUREMENTS,
  type Bound,
  type CatalogueFilters,
} from "./catalogue-filters";
import {
  CRITERION_COLUMNS,
  isTableOnly,
  readEdition,
  readRecordsState,
  RECORD_SORTS,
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
    flight: state.flight,
    patterns: state.patterns,
    pattern_match: state.patternMatch,
    restrictions: state.restrictions,
    restriction_match: state.restrictionMatch,
    tags: state.tags,
    creators: state.creators.map(Number),
    creator_match: state.creatorMatch,
    attachments: state.attachments,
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
    version: state.version ?? null,
    sort: API_SORTS[state.sort],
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
    view: state.view === "table" ? "grid" : "series",
    sort: RECORD_SORTS[state.sort],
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
  for (const { measurement, min, max } of filter.measurements.toSorted(
    (a, b) => MEASUREMENTS.indexOf(a.measurement) - MEASUREMENTS.indexOf(b.measurement),
  )) {
    if (min != null) bounds[`${measurement}_min`] = min;
    if (max != null) bounds[`${measurement}_max`] = max;
  }
  // The menu compares addresses. Picks made in a different order still name the same filter.
  const restrictions = filter.restrictions.toSorted();
  const shared = {
    q: unless(filter.q, ""),
    opening: unless(filter.opening, ""),
    door_type: filter.door_orientation === null ? null : lowercase(filter.door_orientation),
    direction: filter.extender_direction === null ? null : lowercase(filter.extender_direction),
    flight: filter.flight === null ? null : lowercase(filter.flight),
    pattern: filter.patterns.toSorted(),
    pattern_match: filter.pattern_match === "any" ? null : filter.pattern_match,
    restriction: restrictions,
    restriction_match: filter.restriction_match === "all" ? null : filter.restriction_match,
    tag: filter.tags.toSorted(),
    creator: filter.creators.toSorted((a, b) => a - b).map(String),
    creator_match: filter.creator_match === "any" ? null : filter.creator_match,
    has: ATTACHMENTS.filter((kind) => filter.attachments.includes(kind)),
    ...bounds,
  };
  if (filter.listing === "builds")
    return buildsRoute.href({
      query: {
        kind: kindTab(filter.kind),
        edition: filter.edition === null ? null : lowercase(filter.edition),
        version: filter.version,
        ...shared,
        sort: buildSort(filter),
      },
    });
  const kind = kindTab(filter.kind) ?? "all";
  const series = !isTableOnly(kind) && filter.view === "series";
  const criteria = CRITERION_COLUMNS.filter((criterion) =>
    filter.record_criteria.includes(criterion),
  );
  return recordsRoute(filter.edition).href({
    query: {
      kind: unless(kind, "door"),
      version: unless(filter.version, "all_time"),
      ...shared,
      ...restrictionQuery(
        { restrictions, restrictionMatch: filter.restriction_match },
        { kind, q: filter.q, creators: shared.creator, tags: filter.tags },
      ),
      view: series || isTableOnly(kind) ? null : "table",
      criterion: series ? (criteria[0] === "smallest" ? null : criteria.slice(0, 1)) : criteria,
      sort: filter.sort === RECORD_SORTS.changed ? "changed" : null,
    },
  });
}

/** The filter's order as the page names it, or null for the page's default. */
const buildSort = ({ sort, q, kind }: BuildsFilter) =>
  unless(
    sortsFor(kindTab(kind), q).find((each) => API_SORTS[each] === sort) ?? defaultSort(q),
    defaultSort(q),
  );

/** Whether the listing is as it first opens, leaving nothing worth saving. */
export const isUnfiltered = (filter: ListingFilter): boolean =>
  listingHref(filter) === (filter.listing === "builds" ? buildsRoute : recordsRoute("Java")).href();
