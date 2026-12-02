import { expect, it } from "vitest";
import { factRows, statusLabel } from "@/features/submissions/status";

it("labels every submission outcome", () => {
  expect(["pending", "approved", "rejected", "cancelled", "stale"].map(statusLabel)).toEqual([
    "Awaiting review",
    "Approved",
    "Rejected",
    "Cancelled",
    "Needs fresh review",
  ]);
});

it("labels submitted facts, keeping zero and false and reading sizes and credits", () => {
  expect(
    factRows({
      dimensions: { width: 9, height: null, depth: 4 },
      opening_time: 0,
      capture: { seamless: false, notes: null },
      tags: ["fast", "small"],
      missing: null,
      empty: [],
      credits: [{ name: "Sam" }, { name: "Alex" }],
    }),
  ).toEqual([
    { key: "dimensions", term: "Dimensions", value: "9 × ? × 4" },
    { key: "opening_time", term: "Opening", value: "0 gt" },
    { key: "Capture.seamless", term: "Capture · Seamless", value: "No" },
    { key: "tags", term: "Tags", value: "fast and small" },
    { key: "credits", term: "Credits", value: "Sam and Alex" },
  ]);
});
