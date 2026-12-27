import type {
  DoorWinningRegion,
  OpeningCondition,
  OpeningGrid,
  OpeningSpan,
  SpanShape,
} from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";

// Exclusions get their own letters so they never reuse a variable of the region they cut.
const REGION_VARIABLES = ["n", "m", "k"] as const;
const EXCLUSION_VARIABLES = ["t", "u", "v"] as const;
const AXES = ["w", "h", "d"] as const;
const SUPERSCRIPTS = "⁰¹²³⁴⁵⁶⁷⁸⁹";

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

/** What a span record covers, such as "3 high, any width", for lists already under its category. */
export function spanLabel({ shape, size, depth = 1 }: OpeningSpan): string {
  const sides = {
    height: () => m.recordsSpanAnyWidth({ size: m.recordsSpanHigh({ size: String(size) }) }),
    width: () => m.recordsSpanAnyHeight({ size: m.recordsSpanWide({ size: String(size) }) }),
    square: () => m.recordsSpanAnySquare(),
    any: () => m.recordsSpanAny(),
  }[shape]();
  return depth === 1 ? sides : m.recordsSpanDeep({ size: sides, depth });
}

/** The most sizes of a stepped range to write out before shortening it. */
const LISTED_SIZES = 4;

/** Sizes along one axis, such as "7 wide and up", "2 to 6 wide" or "3, 5, 7, … wide". */
function describeSizes(
  { first, step, last }: { first: number; step: number; last: number | null },
  unit: (size: string) => string,
): string {
  if (last === 0) return unit(String(first));
  if (step === 1) {
    return last === null
      ? m.recordsSpanFrom({ size: unit(String(first)) })
      : unit(m.recordsSpanBetween({ first: String(first), last: String(first + last) }));
  }
  const sizes = Array.from(
    { length: last !== null && last < LISTED_SIZES ? last + 1 : LISTED_SIZES - 1 },
    (_, index) => String(first + index * step),
  );
  if (last === null) sizes.push("…");
  else if (last >= LISTED_SIZES) sizes.push("…", String(first + last * step));
  return unit(sizes.join(", "));
}

/**
 * A region of a span record in the sizes the span leaves open, such as "2 to 6 wide" for every
 * 3 high door. Regions whose width and height depend on each other fall back to formulas.
 */
export function describeSpanRegion(
  region: DoorWinningRegion,
  shape: SpanShape,
): { opening: string; limits: string[] } {
  const described = describeRegion(region);
  const { origin, steps = [] } = region.domain;
  const [width, height] = origin;
  const sizes = (axis: 0 | 1, unit: (size: string) => string) => {
    const step = steps.find(({ delta }) => delta[axis] !== 0);
    return describeSizes(
      { first: origin[axis], step: step?.delta[axis] ?? 1, last: step ? step.last : 0 },
      unit,
    );
  };
  const wide = () => sizes(0, (size) => m.recordsSpanWide({ size }));
  const high = () => sizes(1, (size) => m.recordsSpanHigh({ size }));
  if (shape === "height") return { ...described, opening: wide() };
  if (shape === "width") return { ...described, opening: high() };
  if (shape === "square")
    return { ...described, opening: sizes(0, (size) => m.recordsSpanSquare({ size })) };
  if (steps.length === 0) return { ...described, opening: `${width} × ${height}` };
  const independent =
    steps.every(({ delta }) => delta.filter((change) => change !== 0).length === 1) &&
    new Set(steps.map(({ delta }) => delta.findIndex((change) => change !== 0))).size ===
      steps.length;
  return independent ? { ...described, opening: `${wide()} · ${high()}` } : described;
}
