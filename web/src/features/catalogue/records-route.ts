import type {
  BuildKind,
  RecordCategorySort,
  RecordCriterion,
  VersionScope,
} from "@/generated/types.gen";
import { Route } from "@/navigation/route";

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
] as const satisfies readonly RecordCriterion[];

const VERSION_SCOPES = ["all_time", "up_to_date"] as const satisfies readonly VersionScope[];
const SORTS = ["catalogue", "recently_changed"] as const satisfies readonly RecordCategorySort[];

export type RecordsState = {
  kind: BuildKind;
  scope: VersionScope;
  /** A door opening such as `3x3`; ignored for other kinds. */
  size: string | null;
  sort: RecordCategorySort;
  tags: string[];
};

export const recordsRoute = new Route<{
  kind: BuildKind;
  scope: VersionScope;
  size: string;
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
  const size = params.get("size");
  return {
    kind,
    scope: pick(VERSION_SCOPES, params.get("scope"), "all_time"),
    size: kind === "door" && size !== null && /^\d+x\d+(?:x\d+)?$/.test(size) ? size : null,
    sort: pick(SORTS, params.get("sort"), "catalogue"),
    tags: params.getAll("tag").filter((tag) => tag !== ""),
  };
}
