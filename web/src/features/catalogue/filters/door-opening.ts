import * as m from "@/locales/messages.gen";
import { openingShapeLabel } from "@/locales/vocabulary.gen";

/** An exact opening as catalogue names write it: "3×3", or "3×3×2" when deeper than 1. */
export function doorOpeningName(
  width: number,
  height: number,
  depth: number | null = null,
): string {
  return depth === null || depth === 1
    ? m.doorOpeningExact({ width, height })
    : m.doorOpeningExactDeep({ width, height, depth });
}

/** The sides of an exact opening such as "5x3x1", or null for any other expression. */
export function openingSides(expression: string): [number, number, number] | null {
  const match = /^(\d+)x(\d+)x(\d+)$/u.exec(expression);
  return match === null ? null : [Number(match[1]), Number(match[2]), Number(match[3])];
}

/** The most sizes of a stepped range to write out before shortening it. */
const LISTED_SIZES = 4;

/** Sizes along one axis, such as "7 wide and up", "2 to 6 wide" or "3, 5, 7, … wide". */
export function describeSizes(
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

const SHAPES = ["square", "wide", "tall"] as const;

/**
 * The openings a door listing offers to pick, in order. They match the API's
 * `SUGGESTED_OPENINGS`, which reports the ones with builds, but are drawn before it answers.
 */
export const OPENING_PICKS = [
  "2x2",
  "3x3",
  "4x4",
  "5x5",
  "6x6",
  "7x7",
  "nxn",
  "nx(n+1)",
  "wide",
  "tall",
] as const;

/**
 * `expression` as people read it: "n×(n+1)", "4+×4+, n≥3", or a shape's name, such as
 * "Wide". Expressions are written with `x` because the multiplication sign is hard to type.
 */
export function openingLabel(expression: string): string {
  const shape = SHAPES.find((name) => name === expression.trim().toLowerCase());
  if (shape !== undefined) return openingShapeLabel(shape) ?? shape;
  return expression
    .replaceAll(/\s*[x×]\s*/giu, "×")
    .replaceAll(">=", "≥")
    .replaceAll("<=", "≤");
}
