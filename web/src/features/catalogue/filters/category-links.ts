import type { CategorySearch } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { doorOrientationLabel } from "@/locales/vocabulary.gen";
import { buildKind, buildsRoute } from "@/features/catalogue/builds/builds-route";
import { categoryLabel } from "@/features/catalogue/builds/presentation";
import { recordsRoute, restrictionQuery } from "@/features/catalogue/records/records-route";

// Every dimension of the category becomes a filter the visitor can remove.
const categoryQuery = (search: CategorySearch) => ({
  kind: buildKind(search.category),
  opening: search.opening ?? undefined,
  door_type: search.door_orientation ?? undefined,
  direction: search.extender_direction ?? undefined,
  length_min: search.length ?? undefined,
  length_max: search.length ?? undefined,
  pattern: search.pattern_slug,
  pattern_match: search.pattern_match === "any" ? undefined : search.pattern_match,
  restriction: search.restriction_slug,
});

/** The builds listing of a record category's contenders: builds with at least its restrictions. */
export const contendersHref = (search: CategorySearch): string =>
  buildsRoute.href({
    query: {
      ...categoryQuery(search),
      edition: search.edition,
      version: search.version_id ?? undefined,
    },
  });

/** The records table narrowed to exactly one category, every criterion side by side. */
export const categoryRecordsHref = (search: CategorySearch): string =>
  recordsRoute(search.edition).href({
    query: {
      ...categoryQuery(search),
      ...restrictionQuery({
        restrictions: search.restriction_slug ?? [],
        restrictionMatch: "exact",
      }),
      view: "grid",
    },
  });

/** A category's short name for breadcrumbs, such as "1x2 Door". Its other filters show on arrival. */
export const categoryName = (search: CategorySearch): string => {
  const kind =
    (search.door_orientation == null ? undefined : doorOrientationLabel(search.door_orientation)) ??
    categoryLabel(search.category);
  return search.opening == null ? kind : m.catalogueCategoryName({ opening: search.opening, kind });
};
