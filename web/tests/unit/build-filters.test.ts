import { render, screen } from "@testing-library/svelte";
import { expect, it } from "vitest";
import BuildFilters from "@/features/catalogue/BuildFilters.svelte";
import * as m from "@/locales/messages.gen";

it("shows the builds page's opening and tags, each removable on its own", () => {
  const url = new URL("https://catalogue.test/builds?kind=door&opening=3x3&tag=zero-tick&page=2");
  render(BuildFilters, {
    url,
    apiBaseUrl: "https://catalogue.test",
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
