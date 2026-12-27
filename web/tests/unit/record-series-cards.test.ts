import { render, screen } from "@testing-library/svelte";
import { expect, it } from "vitest";
import RecordSeriesCards from "@/features/catalogue/records/RecordSeriesCards.svelte";
import { recordSeriesFixtures, seriesSpanFixtures } from "@/workbench/fixtures";

it("links a series' records over many sizes, even when it lists one size", () => {
  const [first] = recordSeriesFixtures();
  if (first === undefined) throw new Error("The series fixture is empty.");
  render(RecordSeriesCards, { records: [first], spans: seriesSpanFixtures() });
  expect(screen.getByRole("link", { name: "3 high, any width" }).getAttribute("href")).toMatch(
    /^\/records\/java\/spans\/5-/,
  );
  expect(screen.getByRole("link", { name: "Any square" })).toBeTruthy();
  expect(screen.getByRole("heading", { level: 3 })).toBeTruthy();
});
