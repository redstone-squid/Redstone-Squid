import type { PublicRecordSummary, RecordsListData } from "@/generated/types.gen";
import type { CatalogueFilters } from "@/features/catalogue/filters/catalogue-filters";
import { DEFAULT_RESTRICTIONS } from "@/features/catalogue/filters/restriction-names";
import type { RecordsState } from "./records-route";

/** One line of the records page's opening view: the filters its "See all" applies. */
type OverviewRow = Pick<CatalogueFilters, "doorType" | "restrictions" | "restrictionMatch">;

export type OverviewSection = { row: OverviewRow; records: PublicRecordSummary[] };

const row = (doorType: "Door" | "Trapdoor", ...picked: string[]): OverviewRow => ({
  doorType,
  restrictions: [...DEFAULT_RESTRICTIONS, ...picked],
  restrictionMatch: "exact",
});

/** Regular doors with no further restrictions, which the home page also shows. */
export const PLAIN_DOORS = row("Door");

/**
 * The kinds of door people look for, which a listing by fewest restrictions would bury. Picked
 * by hand, so each is on the page without opening a filter. Trapdoors are a main kind of door, not
 * a restriction, so they follow the doors with the same restrictions.
 */
export const OVERVIEW_ROWS: readonly OverviewRow[] = [
  PLAIN_DOORS,
  row("Trapdoor"),
  row("Door", "full-seamless"),
  row("Trapdoor", "full-seamless"),
  row("Door", "full-seamless", "no-slime-blocks"),
  row("Door", "full-seamless", "no-observers"),
  row("Door", "full-seamless", "no-slime-blocks", "no-observers"),
  row("Door", "full-floor-hipster"),
];

/** The first few square sizes of a row's regular pattern, for the criterion `state` shows. */
export const overviewQuery = (
  { doorType, restrictions }: OverviewRow,
  state: RecordsState,
): NonNullable<RecordsListData["query"]> => ({
  edition: state.edition,
  version: state.scope,
  build_kind: ["door"],
  criterion: state.criteria,
  door_orientation: doorType === null ? undefined : [doorType],
  pattern_slug: ["regular"],
  pattern_match: "exact",
  restriction_slug: restrictions,
  restriction_match: "exact",
  opening: "nxnx1, n>=2",
  sort: "catalogue",
  page_size: 5,
});
