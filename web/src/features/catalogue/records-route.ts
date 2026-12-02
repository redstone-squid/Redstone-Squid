import type {
  BuildKind,
  OpeningShape,
  RecordCategorySort,
  RecordCriterion,
  RecordView,
} from "@/generated/types.gen";
import { Route } from "@/navigation/route";
import { ANY_DOOR_SIZE, readDoorSize, type DoorSize } from "./door-size";

export type Edition = RecordView["edition"];

/** Editions in switcher order. Each has its own catalogue under `/records/<edition>`. */
export const EDITIONS = ["Java", "Bedrock"] as const satisfies readonly Edition[];

/** The catalogue of `edition`, unlocalized, such as `/records/java`. */
export const editionPath = (edition: Edition): string => `/records/${edition.toLowerCase()}`;

/** The edition a path segment names, or undefined for any other segment. */
export const readEdition = (segment: string | undefined): Edition | undefined =>
  EDITIONS.find((edition) => edition.toLowerCase() === segment);

/** Build kinds in tab order. */
export const BUILD_KINDS = [
  "door",
  "entrance",
  "extender",
  "utility",
] as const satisfies readonly BuildKind[];

/** Criteria in column order: the headline measurements first, compound ones last. */
export const CRITERION_COLUMNS = [
  "smallest",
  "fastest",
  "first",
  "fastest_smallest",
  "smallest_fastest",
  "frontier",
] as const satisfies readonly RecordCriterion[];

const SORTS = ["catalogue", "recently_changed"] as const satisfies readonly RecordCategorySort[];

/**
 * Ways to show the listing: `series` lists one criterion's records by size under each pattern;
 * `grid` puts any criteria side by side for each category.
 */
export const RECORD_VIEWS = ["series", "grid"] as const;
export type RecordsView = (typeof RECORD_VIEWS)[number];

export type RecordsState = {
  edition: Edition;
  kind: BuildKind;
  scope: string;
  view: RecordsView;
  /**
   * Criteria to list, in column order; empty lists every criterion. The series view always
   * names exactly one, smallest unless the query picks another.
   */
  criteria: RecordCriterion[];
  /** Door openings to list; any size for other kinds. */
  size: DoorSize;
  sort: RecordCategorySort;
  tags: string[];
};

/** The records listing of one edition. */
export const recordsRoute = (edition: Edition) =>
  new Route<{
    kind: BuildKind;
    scope: string;
    view: RecordsView;
    criterion: readonly RecordCriterion[];
    min_width: number;
    max_width: number;
    min_height: number;
    max_height: number;
    min_depth: number;
    max_depth: number;
    shape: OpeningShape;
    sort: RecordCategorySort;
    tag: readonly string[];
    page: number;
  }>(editionPath(edition));

const pick = <T extends string>(values: readonly T[], value: string | null, fallback: T): T =>
  values.find((candidate) => candidate === value) ?? fallback;

/**
 * The listing named by the query, falling back to doors in all-time for missing or malformed
 * values. All-time is the default because few builds list their supported versions.
 */
export function readRecordsState(edition: Edition, params: URLSearchParams): RecordsState {
  const kind = pick(BUILD_KINDS, params.get("kind"), "door");
  const view = pick(RECORD_VIEWS, params.get("view"), "series");
  const criteria = CRITERION_COLUMNS.filter((criterion) =>
    params.getAll("criterion").includes(criterion),
  );
  return {
    edition,
    kind,
    scope: /^(?:[a-z][a-z0-9_-]{0,63}|\d{1,5})$/.exec(params.get("scope") ?? "")?.[0] ?? "all_time",
    view,
    criteria: view === "series" ? [criteria[0] ?? "smallest"] : criteria,
    size: kind === "door" ? readDoorSize(params) : ANY_DOOR_SIZE,
    sort: pick(SORTS, params.get("sort"), "catalogue"),
    tags: params.getAll("tag").filter((tag) => tag !== ""),
  };
}
