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

/**
 * The search clauses for an exact opening such as `3x3` or `3x3x2`, since the search query
 * language has no opening expressions; null for any other expression.
 */
export function openingSearchClauses(expression: string): string[] | null {
  const exact = /^\s*(\d+)\s*[x×]\s*(\d+)\s*(?:[x×]\s*(\d+)\s*)?$/iu.exec(expression);
  if (exact === null) return null;
  const [, width = "", height = "", depth] = exact;
  return [
    `door_width:${width}`,
    `door_height:${height}`,
    ...(depth === undefined ? [] : [`door_depth:${depth}`]),
  ];
}
