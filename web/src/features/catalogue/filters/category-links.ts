import { kindTab } from "@/features/catalogue/filters/catalogue-filters";
import type { CategorySearch, RecordRelease } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { buildKindLabel, doorOrientationLabel } from "@/locales/vocabulary.gen";
import { buildsRoute } from "@/features/catalogue/builds/builds-route";
import { releaseNumber } from "@/features/catalogue/releases";
import { lowercase } from "@/navigation/query";
import { recordsRoute, restrictionQuery } from "@/features/catalogue/records/records-route";

// Every dimension of the category becomes a filter the visitor can remove.
const categoryQuery = (search: CategorySearch) => ({
  kind: kindTab(search.category),
  opening: search.opening ?? undefined,
  door_type: search.door_orientation == null ? undefined : lowercase(search.door_orientation),
  direction: search.extender_direction == null ? undefined : lowercase(search.extender_direction),
  flight: search.flight == null ? undefined : lowercase(search.flight),
  length_min: search.length ?? undefined,
  length_max: search.length ?? undefined,
  pattern: search.pattern_slug,
  // Flying machines have no patterns to match.
  pattern_match:
    search.pattern_match === "any" || (search.pattern_slug ?? []).length === 0
      ? undefined
      : search.pattern_match,
  restriction: search.restriction_slug,
});

/**
 * The builds listing of a record category's contenders: builds with at least its restrictions,
 * and compatible with `release` when the record is of one.
 */
export const contendersHref = (search: CategorySearch, release?: RecordRelease | null): string =>
  buildsRoute.href({
    query: {
      ...categoryQuery(search),
      edition: lowercase(search.edition),
      version: release == null ? undefined : releaseNumber(release),
    },
  });

/** The records table narrowed to exactly one category, every criterion side by side. */
export const categoryRecordsHref = (search: CategorySearch): string =>
  recordsRoute(search.edition).href({
    query: {
      ...categoryQuery(search),
      ...restrictionQuery(
        { restrictions: search.restriction_slug ?? [], restrictionMatch: "exact" },
        { kind: kindTab(search.category) ?? "all", q: "", creators: [], tags: [] },
      ),
      view: "table",
    },
  });

/** A category's short name for breadcrumbs, such as "1x2 Door". Its other filters show on arrival. */
export const categoryName = (search: CategorySearch): string => {
  const kind =
    (search.door_orientation == null ? undefined : doorOrientationLabel(search.door_orientation)) ??
    buildKindLabel(search.category);
  return search.opening == null ? kind : m.catalogueCategoryName({ opening: search.opening, kind });
};
