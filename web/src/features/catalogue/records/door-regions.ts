import { describeSizes, doorOpeningName } from "@/features/catalogue/filters/door-opening";
import type { DoorWinningRegion, OpeningGrid, OpeningSpan, SpanShape } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

type Opening = OpeningGrid["origin"];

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

/** The opening reached by taking each step of a grid the given number of times. */
function openingAt({ origin, steps = [] }: OpeningGrid, times: readonly number[]): Opening {
  const [width, height, depth] = origin;
  const moved = (axis: 0 | 1 | 2) =>
    steps.reduce((sum, { delta }, index) => sum + delta[axis] * (times[index] ?? 0), 0);
  return [width + moved(0), height + moved(1), depth + moved(2)];
}

/** Sizes whose width and height change together, such as "2×3, 3×4, 4×5, …". */
function listOpenings(grid: OpeningGrid): string {
  const steps = grid.steps ?? [];
  const [step] = steps;
  const name = (times: number[]) => doorOpeningName(...openingAt(grid, times));
  if (step === undefined || steps.length > 1)
    return [
      name([]),
      ...steps.map((_, index) => name(steps.map((__, other) => (other === index ? 1 : 0)))),
      "…",
    ].join(", ");
  const { last } = step;
  if (last !== null && last <= 3)
    return Array.from({ length: last + 1 }, (_, index) => name([index])).join(", ");
  return [name([0]), name([1]), name([2]), "…", ...(last === null ? [] : [name([last])])].join(
    ", ",
  );
}

/** Every opening of a grid, naming only the sides that `shape` leaves open. */
function describeGrid(grid: OpeningGrid, shape: SpanShape): string {
  const { origin, steps = [] } = grid;
  const sizes = (axis: 0 | 1 | 2, unit: (size: string) => string) => {
    const step = steps.find(({ delta }) => delta[axis] !== 0);
    return describeSizes(
      { first: origin[axis], step: step?.delta[axis] ?? 1, last: step ? step.last : 0 },
      unit,
    );
  };
  const wide = () => sizes(0, (size) => m.recordsSpanWide({ size }));
  const high = () => sizes(1, (size) => m.recordsSpanHigh({ size }));
  const square = () => sizes(0, (size) => m.recordsSpanSquare({ size }));
  if (shape === "height") return wide();
  if (shape === "width") return high();
  if (shape === "square") return square();
  if (steps.length === 0) return doorOpeningName(...origin);
  const deep =
    origin[2] === 1 && steps.every(({ delta }) => delta[2] === 0)
      ? []
      : [sizes(2, (size) => m.doorSizesDeep({ size }))];
  // Each side has its own step, so the sides vary freely.
  if (steps.every(({ delta }) => delta.filter((change) => change !== 0).length === 1))
    return [wide(), high(), ...deep].join(" · ");
  const [step] = steps;
  if (
    steps.length === 1 &&
    origin[0] === origin[1] &&
    step?.delta[0] === step?.delta[1] &&
    step?.delta[2] === 0
  )
    return [square(), ...deep].join(" · ");
  return listOpenings(grid);
}

/**
 * A region's sizes in words, such as "2 to 6 wide" for every 3 high door, with a line for each
 * thing that narrows them. Without a `shape` both sides are named.
 */
export function describeRegion(
  { domain, conditions = [], excluded_lines = [] }: DoorWinningRegion,
  shape: SpanShape = "any",
): { opening: string; limits: string[] } {
  return {
    opening: describeGrid(domain, shape),
    limits: [
      // The exact conditions are polynomials, which say nothing to a reader.
      ...(conditions.length > 0 ? [m.recordsRegionSome()] : []),
      ...excluded_lines.map((line) =>
        m.recordsRegionExcept({ opening: describeGrid(line, "any") }),
      ),
    ],
  };
}

function gridContains({ origin, steps = [] }: OpeningGrid, opening: Opening): boolean {
  const left = opening.map((side, axis) => side - (origin[axis] ?? 0));
  for (const { delta, last } of steps) {
    const axis = delta.findIndex((change) => change !== 0);
    const times = (left[axis] ?? 0) / (delta[axis] ?? 1);
    if (!Number.isInteger(times) || times < 0 || (last !== null && times > last)) return false;
    for (const [side, change] of delta.entries()) left[side] = (left[side] ?? 0) - times * change;
  }
  return left.every((rest) => rest === 0);
}

export const regionContains = (
  { domain, conditions = [], excluded_lines = [] }: DoorWinningRegion,
  opening: Opening,
): boolean =>
  gridContains(domain, opening) &&
  !excluded_lines.some((line) => gridContains(line, opening)) &&
  conditions.every(({ terms, sign }) => {
    const value = terms.reduce(
      (sum, [powers, coefficient]) =>
        sum +
        powers.reduce((term, power, axis) => term * (opening[axis] ?? 0) ** power, coefficient),
      0,
    );
    return Math.sign(value) === sign;
  });

/** How many blocks an opening is from the box around a region's sizes. */
export function regionDistance({ domain }: DoorWinningRegion, opening: Opening): number {
  const { origin, steps = [] } = domain;
  return opening.reduce((sum, side, axis) => {
    const first = origin[axis] ?? 0;
    const last = steps.reduce(
      (end, { delta, last: times }) =>
        delta[axis] === 0 ? end : end + (delta[axis] ?? 0) * (times ?? Infinity),
      first,
    );
    return sum + Math.max(first - side, 0, side - last);
  }, 0);
}
