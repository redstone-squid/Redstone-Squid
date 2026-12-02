import { render, screen } from "@testing-library/svelte";
import { expect, it } from "vitest";
import BuildFilters from "@/features/catalogue/BuildFilters.svelte";
import { readBuildsState } from "@/features/catalogue/builds-route";
import * as m from "@/locales/messages.gen";

it("shows the builds page's size and tags on pills that each clear only themselves", () => {
  const url = new URL(
    "https://catalogue.test/builds?kind=door&min_width=3&max_width=3&min_height=3&max_height=3&tag=zero-tick&page=2",
  );
  render(BuildFilters, {
    url,
    state: readBuildsState(url.searchParams),
    tagNames: { "zero-tick": "Zero tick" },
  });

  expect(screen.getByRole("button", { name: `${m.buildsOpening()} 3×3` })).toBeVisible();
  expect(
    screen.getByRole("link", { name: m.buildsRemoveFilter({ filter: m.buildsTags() }) }),
  ).toHaveAttribute("href", "/builds?kind=door&min_width=3&max_width=3&min_height=3&max_height=3");
  expect(screen.getByRole("link", { name: m.buildsClearFilters() })).toHaveAttribute(
    "href",
    "/builds?kind=door",
  );
});
