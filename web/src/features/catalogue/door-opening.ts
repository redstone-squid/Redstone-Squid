import * as m from "@/locales/messages.gen";
import { openingShapeLabel } from "@/locales/vocabulary.gen";

/**
 * The opening expression a listing's query names, such as `3x3` or `nx(n+1), n>=3`; empty for
 * any opening. The API parses it and reports mistakes, so it is passed on as typed.
 */
export function readOpening(params: URLSearchParams): string {
  return (params.get("opening") ?? "").trim();
}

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
