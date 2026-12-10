import { render, screen } from "@testing-library/svelte";
import { expect, it } from "vitest";
import BuildFilters from "@/features/catalogue/BuildFilters.svelte";
import { contendersHref } from "@/features/catalogue/category-links";
import * as m from "@/locales/messages.gen";
import { searchFieldLabel } from "@/locales/vocabulary.gen";

it("shows the builds page's opening and tags, each removable on its own", () => {
  const url = new URL("https://catalogue.test/builds?kind=door&opening=3x3&tag=zero-tick&page=2");
  render(BuildFilters, {
    url,
    choices: {
      patterns: [],
      restrictions: [],
      tags: [{ value: "zero-tick", name: "Zero tick", available: true, restriction_type: null }],
    },
    openings: [{ expression: "3x3", builds: 4 }],
  });

  expect(screen.getByRole("textbox", { name: m.doorOpeningLabel() })).toHaveValue("3x3");
  expect(screen.getByRole("link", { name: m.doorOpeningAny() })).toHaveAttribute(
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

it("shows every filter an extender category link sets in the bar, each removable", () => {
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
    choices: {
      patterns: [{ value: "regular", name: "Regular", available: true, restriction_type: null }],
      restrictions: [
        { value: "no-slime", name: "No slime", available: true, restriction_type: "component" },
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
    searchFieldLabel("extender_length") ?? "",
  ])
    expect(screen.getByRole("link", { name: m.recordsFilterClear({ filter }) })).toBeVisible();
});
