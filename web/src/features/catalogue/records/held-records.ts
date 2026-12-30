import { groupBy, sortBy } from "es-toolkit";
import type { Holding, RestrictionGroup } from "@/generated/types.gen";
import { CRITERION_COLUMNS } from "./records-route";

/** Whether the build holds the record all-time or in the newest release. */
export const heldNow = (title: Holding): boolean =>
  title.all_time === true || (title.aliases ?? []).includes("up_to_date");

/** How many categories a build page sums up beside the media before listing the rest below. */
const CATEGORY_LIMIT = 3;

const keyOf = (title: Holding) => `${title.edition}|${title.category_name.inline}`;

/**
 * Splits a build's records into `categories`, the broadest ones it holds a record in now, and
 * `rest`, the groups of every other record. A category's records are grouped by the day they
 * began, oldest first, in the order the records page lists criteria.
 */
export function heldRecords(groups: RestrictionGroup[]) {
  const current = groups.flatMap((group) => group.holdings).filter(heldNow);
  const categories = sortBy(Object.values(groupBy(current, keyOf)), [
    ([title]) => title?.restrictions?.length ?? 0,
  ]).slice(0, CATEGORY_LIMIT);
  const shown = new Set(categories.flat());
  return {
    categories: categories.flatMap((titles) => {
      const [first] = titles;
      if (first === undefined) return [];
      const ordered = sortBy(titles, [(title) => CRITERION_COLUMNS.indexOf(title.criterion)]);
      const days = groupBy(ordered, (title) => title.since?.slice(0, 10) ?? "");
      return [
        {
          key: keyOf(first),
          name: first.category_name.inline,
          edition: first.edition,
          days: sortBy(Object.entries(days), [([day]) => day]).map(([day, records]) => ({
            day,
            since: records[0]?.since ?? null,
            records,
          })),
        },
      ];
    }),
    rest: groups
      .map((group) => ({ ...group, holdings: group.holdings.filter((title) => !shown.has(title)) }))
      .filter((group) => group.holdings.length > 0),
  };
}
