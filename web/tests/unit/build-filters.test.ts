import { render, screen, within } from "@testing-library/svelte";
import { expect, it } from "vitest";
import BuildFilters from "@/features/catalogue/builds/BuildFilters.svelte";
import { buildsQuery, readBuildsState } from "@/features/catalogue/builds/builds-route";
import { contendersHref } from "@/features/catalogue/filters/category-links";
import * as m from "@/locales/messages.gen";
import {
  extenderDirectionLabel,
  flightLabel,
  restrictionTypeLabel,
} from "@/locales/vocabulary.gen";

it("shows the builds page's opening and tags, each removable on its own", () => {
  const url = new URL("https://catalogue.test/builds?kind=door&opening=3x3&tag=zero-tick&page=2");
  render(BuildFilters, {
    url,
    apiBaseUrl: "https://api.test",
    choices: {
      patterns: [],
      restrictions: [],
      tags: [{ value: "zero-tick", name: "Zero tick", builds: 1, restriction_type: null }],
    },
    openings: [{ expression: "3x3", builds: 4 }],
  });

  const sizes = within(screen.getByRole("navigation", { name: m.doorOpeningLabel() }));
  expect(sizes.getByRole("link", { name: /^3×3/ })).toHaveAttribute("aria-current", "true");
  expect(sizes.getByRole("link", { name: m.doorOpeningAny() })).toHaveAttribute(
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
    category: "extender",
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
      patterns: [{ value: "regular", name: "Regular", builds: 1, restriction_type: null }],
      restrictions: [
        { value: "no-slime", name: "No slime", builds: 1, restriction_type: "component" },
      ],
      tags: [],
      extender_directions: ["Upward"],
      extender_lengths: [6],
    },
    openings: [],
  });

  for (const value of ["6", extenderDirectionLabel("Upward") ?? ""])
    expect(screen.getByRole("link", { name: value })).toHaveAttribute("aria-current", "true");
  for (const filter of [m.recordsFilterPattern(), restrictionTypeLabel("component") ?? ""])
    expect(screen.getByRole("link", { name: m.recordsFilterClear({ filter }) })).toBeVisible();
});

it("lists the builds of a flying machine category and leaves its bounds removable", () => {
  const href = contendersHref({
    category: "flying_machine",
    edition: "Java",
    flight: "2-way Horizontal",
    pattern_slug: [],
    pattern_match: "exact",
    restriction_slug: [],
  });
  const url = new URL(
    `${href}&speed_min=2.5&push_limit_max=12&piston_count_max=6`,
    "https://catalogue.test",
  );
  expect(buildsQuery(readBuildsState(url.searchParams))).toMatchObject({
    category: ["flying_machine"],
    flight: "2-way Horizontal",
    speed_min: 2.5,
    push_limit_max: 12,
    piston_count_max: 6,
  });
  render(BuildFilters, {
    url,
    apiBaseUrl: "https://api.test",
    choices: { patterns: [], restrictions: [], tags: [], flights: ["Horizontal"] },
    openings: [],
  });

  expect(screen.getByRole("link", { name: flightLabel("2-way Horizontal") })).toHaveAttribute(
    "aria-current",
    "true",
  );
  expect(screen.getByRole("button", { name: `${m.buildSpeed()} ≥ 2.5` })).toBeVisible();
  expect(
    screen.getByRole("link", { name: m.recordsFilterClear({ filter: m.buildPushLimit() }) }),
  ).toBeVisible();
  expect(screen.getByRole("button", { name: `${m.buildPistons()} ≤ 6` })).toBeVisible();
  // Restrictions and patterns of other kinds of build stay away.
  expect(
    screen.queryByRole("button", { name: restrictionTypeLabel("wiring-placement") }),
  ).toBeNull();
  expect(screen.queryByRole("button", { name: new RegExp(m.recordsFilterPattern()) })).toBeNull();
});
