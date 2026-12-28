import { expect, it } from "vitest";
import { describeRegion } from "@/features/catalogue/records/door-regions";
import type { OpeningGrid, SpanShape } from "@/generated/types.gen";

it.each<[SpanShape, OpeningGrid, string]>([
  ["height", { origin: [5, 3, 1] }, "5 wide"],
  ["height", { origin: [7, 3, 1], steps: [{ delta: [1, 0, 0], last: null }] }, "7 wide and up"],
  ["width", { origin: [4, 2, 1], steps: [{ delta: [0, 1, 0], last: 4 }] }, "2 to 6 high"],
  ["height", { origin: [3, 3, 1], steps: [{ delta: [2, 0, 0], last: null }] }, "3, 5, 7, … wide"],
  ["height", { origin: [3, 3, 1], steps: [{ delta: [2, 0, 0], last: 9 }] }, "3, 5, 7, …, 21 wide"],
  ["square", { origin: [2, 2, 1], steps: [{ delta: [2, 2, 0], last: 2 }] }, "2, 4, 6 square"],
  [
    "any",
    { origin: [2, 3, 1], steps: [{ delta: [1, 0, 0], last: null }] },
    "2 wide and up · 3 high",
  ],
  ["any", { origin: [3, 3, 1], steps: [{ delta: [1, 1, 0], last: null }] }, "3 square and up"],
  ["any", { origin: [2, 3, 1], steps: [{ delta: [1, 1, 0], last: 8 }] }, "2×3, 3×4, 4×5, …, 10×11"],
])("describes %s openings %j as %s", (shape, domain, expected) => {
  const region = { domain, resolution: { holder_ids: [1] }, configurations: [] };
  expect(describeRegion(region, shape).opening).toBe(expected);
});
