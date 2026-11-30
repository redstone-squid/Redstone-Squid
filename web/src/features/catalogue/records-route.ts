import type {
  BuildKind,
  OpeningShape,
  RecordCategorySort,
  RecordCriterion,
  VersionScope,
} from "@/generated/types.gen";
import { Route } from "@/navigation/route";
import { ANY_DOOR_SIZE, readDoorSize, type DoorSize } from "./door-size";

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

const VERSION_SCOPES = ["all_time", "up_to_date"] as const satisfies readonly VersionScope[];
const SORTS = ["catalogue", "recently_changed"] as const satisfies readonly RecordCategorySort[];

export type RecordsState = {
  kind: BuildKind;
  scope: VersionScope;
  /** Criteria to list, in column order; empty lists every criterion. */
  criteria: RecordCriterion[];
  /** Door openings to list; any size for other kinds. */
  size: DoorSize;
  sort: RecordCategorySort;
  tags: string[];
};

export const recordsRoute = new Route<{
  kind: BuildKind;
  scope: VersionScope;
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
}>("/records");

const pick = <T extends string>(values: readonly T[], value: string | null, fallback: T): T =>
  values.find((candidate) => candidate === value) ?? fallback;

/**
 * The listing named by the query, falling back to doors in all-time for missing or unknown
 * values. All-time is the default because few builds list their supported versions.
 */
export function readRecordsState(params: URLSearchParams): RecordsState {
  const kind = pick(BUILD_KINDS, params.get("kind"), "door");
  return {
    kind,
    scope: pick(VERSION_SCOPES, params.get("scope"), "all_time"),
    criteria: CRITERION_COLUMNS.filter((criterion) =>
      params.getAll("criterion").includes(criterion),
    ),
    size: kind === "door" ? readDoorSize(params) : ANY_DOOR_SIZE,
    sort: pick(SORTS, params.get("sort"), "catalogue"),
    tags: params.getAll("tag").filter((tag) => tag !== ""),
  };
}
