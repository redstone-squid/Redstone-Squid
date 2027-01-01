import type { CategorySearch, RecordRelease } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { buildKindLabel, doorOrientationLabel } from "@/locales/vocabulary.gen";
import { buildsHref } from "@/features/catalogue/builds/builds-route";
import { recordsHref } from "@/features/catalogue/records/records-route";
import { releaseNumber } from "@/features/catalogue/releases";
import type { CatalogueFilters } from "./catalogue-filters";

// Every dimension of the category becomes a filter the visitor can remove.
const categoryFilters = (search: CategorySearch): CatalogueFilters => ({
  q: "",
  kind: search.category,
  opening: search.opening ?? "",
  door_orientation: search.door_orientation ?? null,
  extender_direction: search.extender_direction ?? null,
  flight: search.flight ?? null,
  patterns: search.pattern_slug ?? [],
  pattern_match: search.pattern_match ?? "any",
  restrictions: search.restriction_slug ?? [],
  restriction_match: "all",
  tags: [],
  creators: [],
  creator_match: "any",
  measurements:
    search.length == null
      ? []
      : [{ measurement: "length", min: search.length, max: search.length }],
  attachments: [],
});

/**
 * The builds listing of a record category's contenders: builds with at least its restrictions,
 * and compatible with `release` when the record is of one.
 */
export const contendersHref = (search: CategorySearch, release?: RecordRelease | null): string =>
  buildsHref({
    listing: "builds",
    ...categoryFilters(search),
    edition: search.edition,
    version: release == null ? null : releaseNumber(release),
    sort: "newest",
  });

/** The records table narrowed to exactly one category, every criterion side by side. */
export const categoryRecordsHref = (search: CategorySearch): string =>
  recordsHref({
    listing: "records",
    ...categoryFilters(search),
    restriction_match: "exact",
    edition: search.edition,
    version: "all_time",
    record_criteria: [],
    view: "grid",
    sort: "catalogue",
  });

/** A category's short name for breadcrumbs, such as "1x2 Door". Its other filters show on arrival. */
export const categoryName = (search: CategorySearch): string => {
  const kind =
    (search.door_orientation == null ? undefined : doorOrientationLabel(search.door_orientation)) ??
    buildKindLabel(search.category);
  return search.opening == null ? kind : m.catalogueCategoryName({ opening: search.opening, kind });
};
