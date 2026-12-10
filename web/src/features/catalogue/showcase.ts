import type { RecordsCategoriesData } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

/** A home page row: the smallest record of one door category at each square size. */
export type ShowcaseRow = {
  title: () => string;
  query: Query;
};

type Query = NonNullable<RecordsCategoriesData["query"]>;
type Orientation = NonNullable<Query["door_orientation"]>[number];

const row = (
  title: () => string,
  orientation: Orientation,
  restrictions: string[],
): ShowcaseRow => ({
  title,
  query: {
    build_kind: ["door"],
    criterion: ["smallest"],
    door_orientation: [orientation],
    pattern_slug: ["regular"],
    pattern_match: "exact",
    restriction_slug: restrictions,
    restriction_match: "exact",
    opening: "nxnx1, 2<=n<=13",
    sort: "catalogue",
    page_size: 12,
  },
});

const NO_SLIME = ["full-seamless", "no-slime-blocks"];

export const SHOWCASE_ROWS: ShowcaseRow[] = [
  row(m.homeShowcaseDoorsNoSlime, "Door", NO_SLIME),
  row(m.homeShowcaseDoorsNoSlimeObservers, "Door", [...NO_SLIME, "no-observers"]),
  row(m.homeShowcaseTrapdoorsNoSlime, "Trapdoor", NO_SLIME),
  row(m.homeShowcaseTrapdoorsNoSlimeObservers, "Trapdoor", [...NO_SLIME, "no-observers"]),
];
