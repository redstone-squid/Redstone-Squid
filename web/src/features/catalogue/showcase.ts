import type { RecordsCategoriesData } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

/** A home page row: the smallest record of one door category at each square size. */
export type ShowcaseRow = {
  title: () => string;
  query: Query;
};

type Query = NonNullable<RecordsCategoriesData["query"]>;
type Orientation = NonNullable<Query["door_orientation"]>[number];

const row = (title: () => string, orientation: Orientation, tags: string[]): ShowcaseRow => ({
  title,
  query: {
    build_kind: ["door"],
    criterion: ["smallest"],
    door_orientation: [orientation],
    tag_slug: tags,
    exact_tags: true,
    door_shape: "square",
    door_width_min: 2,
    door_width_max: 13,
    door_depth_max: 1,
    sort: "catalogue",
    page_size: 12,
  },
});

const FULL_SEAMLESS_REGULAR = ["regular", "full-seamless", "no-slime-blocks"];

export const SHOWCASE_ROWS: ShowcaseRow[] = [
  row(m.homeShowcaseDoorsNoSlime, "Door", FULL_SEAMLESS_REGULAR),
  row(m.homeShowcaseDoorsNoSlimeObservers, "Door", [...FULL_SEAMLESS_REGULAR, "no-observers"]),
  row(m.homeShowcaseTrapdoorsNoSlime, "Trapdoor", FULL_SEAMLESS_REGULAR),
  row(m.homeShowcaseTrapdoorsNoSlimeObservers, "Trapdoor", [
    ...FULL_SEAMLESS_REGULAR,
    "no-observers",
  ]),
];
