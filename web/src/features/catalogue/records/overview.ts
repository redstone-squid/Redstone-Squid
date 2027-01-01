import type { PublicRecordSummary, RecordsListData } from "@/generated/types.gen";
import type { CatalogueFilters } from "@/features/catalogue/filters/catalogue-filters";
import { DEFAULT_RESTRICTIONS } from "@/features/catalogue/filters/restriction-names";
import type { RecordsState } from "./records-route";

/** One line of the records page's opening view: the filters its "See all" applies. */
type OverviewRow = Pick<
  CatalogueFilters,
  "door_orientation" | "restrictions" | "restriction_match"
>;

export type OverviewSection = { row: OverviewRow; records: PublicRecordSummary[] };

/** The home page shows just the first row of the overview. */
export const plainDoorsQuery = (state: RecordsState): NonNullable<RecordsListData["query"]> => ({
  edition: state.edition,
  version: state.version,
  build_kind: ["door"],
  criterion: state.record_criteria,
  door_orientation: ["Door"],
  pattern_slug: ["regular"],
  pattern_match: "exact",
  restriction_slug: [...DEFAULT_RESTRICTIONS],
  restriction_match: "exact",
  opening: "nxnx1, n>=2",
  sort: "catalogue",
  page_size: 5,
});
