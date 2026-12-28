import { render, screen } from "@testing-library/svelte";
import { expect, it } from "vitest";
import BuildFilters from "@/features/catalogue/builds/BuildFilters.svelte";
import { contendersHref } from "@/features/catalogue/filters/category-links";
import * as m from "@/locales/messages.gen";

it("shows the builds page's opening and tags, each removable on its own", () => {
  const url = new URL("https://catalogue.test/builds?kind=door&opening=3x3&tag=zero-tick&page=2");
  render(BuildFilters, {
    url,
    apiBaseUrl: "https://api.test",
    choices: {
      anyCreators: false,
      patterns: [],
      restrictions: [],
      tags: [{ value: "zero-tick", name: "Zero tick", builds: 1, restriction_type: null }],
    },
    openings: [{ expression: "3x3", builds: 4 }],
  });

  expect(screen.getByRole("button", { name: `${m.doorOpeningLabel()} 3×3` })).toBeVisible();
  expect(screen.getByRole("link", { name: m.doorOpeningClear() })).toHaveAttribute(
    "href",
    "/builds?kind=door&tag=zero-tick",
  );
  expect(
    screen.getByRole("link", { name: m.recordsFilterClear({ filter: m.recordsTags() }) }),
  ).toHaveAttribute("href", "/builds?kind=door&opening=3x3");
  expect(screen.getByRole("link", { name: m.buildsClearFilters() })).toHaveAttribute(
    "href",
    "/builds?kind=door",
  );
});

it("shows every filter an extender category link sets, each removable", () => {
  const href = contendersHref({
    category: "Extender",
    edition: "Java",
    extender_direction: "Upward",
    length: 6,
    pattern_slug: ["regular"],
    pattern_match: "exact",
    restriction_slug: ["no-slime"],
  });
  render(BuildFilters, {
    url: new URL(href, "https://catalogue.test"),
    apiBaseUrl: "https://api.test",
    choices: {
      anyCreators: false,
      patterns: [{ value: "regular", name: "Regular", builds: 1, restriction_type: null }],
      restrictions: [
        { value: "no-slime", name: "No slime", builds: 1, restriction_type: "component" },
      ],
      tags: [],
      extender_directions: ["Upward"],
    },
    openings: [],
  });

  for (const filter of [
    m.recordsFilterDirection(),
    m.recordsFilterPattern(),
    m.recordsFilterRestrictions(),
    m.recordsFilterSize(),
  ])
    expect(screen.getByRole("link", { name: m.recordsFilterClear({ filter }) })).toBeVisible();
});
