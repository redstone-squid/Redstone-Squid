import { expect, it } from "vitest";
import { statusLabel } from "@/locales/review";
import { changeRows, factRows } from "@/features/submissions/status";

it("labels every submission outcome", () => {
  expect(
    ["pending", "changes_requested", "approved", "rejected", "cancelled", "stale"].map(statusLabel),
  ).toEqual([
    "Awaiting review",
    "Changes requested",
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
    { key: "dimensions", term: "Build dimensions", value: "9 × ? × 4" },
    { key: "opening_time", term: "Opening time", value: "0 gt" },
    { key: "Capture.seamless", term: "Capture · Seamless", value: "No" },
    { key: "tags", term: "Tags", value: "fast and small" },
    { key: "credits", term: "Credits", value: "Sam and Alex" },
  ]);
});

it("reads an edit's changes as diff rows, keeping values it cannot format", () => {
  expect(
    changeRows([
      { field: "dimensions", before: [9, null, 4], after: [9, 6, 4] },
      { field: "display_name", before: null, after: "Bolt" },
      { field: "links", before: [{ url: "https://a" }], after: [] },
    ]),
  ).toEqual([
    { label: "Build dimensions", before: "9 × ? × 4", after: "9 × 6 × 4", kind: "changed" },
    { label: "Title", before: null, after: "Bolt", kind: "added" },
    { label: "Links", before: '[{"url":"https://a"}]', after: null, kind: "removed" },
  ]);
});
