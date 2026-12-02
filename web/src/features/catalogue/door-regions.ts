import type {
  DoorRecordQuery,
  DoorRegionAttempt,
  DoorWinningRegion,
  OpeningCondition,
  OpeningGrid,
  RegionAnalysisStatus,
} from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";

// Exclusions get their own letters so they never reuse a variable of the region they cut.
const REGION_VARIABLES = ["n", "m", "k"] as const;
const EXCLUSION_VARIABLES = ["t", "u", "v"] as const;
const AXES = ["w", "h", "d"] as const;
const SUPERSCRIPTS = "⁰¹²³⁴⁵⁶⁷⁸⁹";

const ANALYSIS_NOTES = {
  unsupported: m.recordsRegionUnsupported,
  limit_exceeded: m.recordsRegionLimitExceeded,
  timed_out: m.recordsRegionTimedOut,
} satisfies Record<Exclude<RegionAnalysisStatus, "exact">, () => string>;

const ALL_TIME = {
  Java: m.recordsRegionAllTimeJava,
  Bedrock: m.recordsRegionAllTimeBedrock,
} satisfies Record<NonNullable<DoorRecordQuery["edition"]>, () => string>;

/** The label for a query without a version, which covers every release of its edition. */
export const allTimeLabel = ({ edition = "Java" }: DoorRecordQuery): string => ALL_TIME[edition]();

/**
 * An opening grid as axis formulas in step variables with their ranges, such as
 * "(2n+3) × 4 for n ≥ 0". A depth fixed at 1 is left out, as in door names.
 */
function describeGrid(grid: OpeningGrid, variables: readonly string[]): string {
  const steps = grid.steps ?? [];
  const axes = grid.origin.map((origin, axis) => {
    const index = steps.findIndex((step) => step.delta[axis] !== 0);
    const step = steps[index];
    if (step === undefined) return String(origin);
    const increment = step.delta[axis];
    return `(${increment === 1 ? "" : String(increment)}${variables[index] ?? ""}+${String(origin)})`;
  });
  if (axes[2] === "1") axes.pop();
  const opening = axes.join(" × ");
  const bounds = steps.map((step, index) => {
    const variable = variables[index] ?? "";
    return step.last === null
      ? m.recordsRegionUnbounded({ variable })
      : m.recordsRegionBounded({ variable, maximum: step.last });
  });
  return bounds.length === 0
    ? opening
    : m.recordsRegionRanged({ opening, bounds: formatList(bounds) });
}

function superscript(power: number): string {
  return power === 1
    ? ""
    : String(power).replaceAll(/\d/gu, (digit) => SUPERSCRIPTS[Number(digit)] ?? "");
}

/** A polynomial sign condition in opening width, height and depth, such as "w² − 2h + 1 < 0". */
function describeCondition({ terms, sign }: OpeningCondition): string {
  const polynomial = terms
    .map(([powers, coefficient], index) => {
      const product = powers
        .map((power, axis) => (power === 0 ? "" : `${AXES[axis] ?? ""}${superscript(power)}`))
        .join("");
      const magnitude = Math.abs(coefficient);
      const term = `${magnitude === 1 && product !== "" ? "" : String(magnitude)}${product}`;
      if (index === 0) return coefficient < 0 ? `−${term}` : term;
      return `${coefficient < 0 ? "−" : "+"} ${term}`;
    })
    .join(" ");
  const relation = sign < 0 ? "<" : sign > 0 ? ">" : "=";
  return `${polynomial === "" ? "0" : polynomial} ${relation} 0`;
}

/** A region's openings, and the conditions and exclusions that narrow them, one line each. */
export function describeRegion(region: DoorWinningRegion): { opening: string; limits: string[] } {
  const conditions = (region.conditions ?? []).map(describeCondition);
  return {
    opening: describeGrid(region.domain, REGION_VARIABLES),
    limits: [
      ...(conditions.length > 0
        ? [m.recordsRegionConditions({ conditions: formatList(conditions) })]
        : []),
      ...(region.excluded_lines ?? []).map((line) =>
        m.recordsRegionExcept({ opening: describeGrid(line, EXCLUSION_VARIABLES) }),
      ),
    ],
  };
}

/** Why the latest analysis published nothing new, or null when it was exact. */
export function analysisNote(attempt: DoorRegionAttempt): string | null {
  // Only retired attempts lack a result, and the listing leaves retired queries out.
  const status = attempt.result?.status ?? "exact";
  return status === "exact" ? null : ANALYSIS_NOTES[status]();
}
