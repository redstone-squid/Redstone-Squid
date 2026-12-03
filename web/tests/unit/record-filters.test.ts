import { fireEvent, render, screen } from "@testing-library/svelte";
import { expect, it, vi } from "vitest";
import DoorSizeFilter from "@/features/catalogue/DoorSizeFilter.svelte";
import RecordFilters from "@/features/catalogue/RecordFilters.svelte";
import { readRecordsState, recordsFilterQuery } from "@/features/catalogue/records-route";
import type { RecordCategoryChoices } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

const choices: RecordCategoryChoices = {
  matching: { records: 4, builds: 3 },
  kinds: { door: { records: 4, builds: 3 } },
  criteria: {},
  door_sizes: [
    { width: 1, height: 1, depth: 1, records: 3, builds: 2 },
    { width: 24, height: 2, depth: 1, records: 1, builds: 1 },
  ],
  door_orientations: { Door: { records: 4, builds: 3 } },
  tags: [
    {
      slug: "regular",
      name: "Regular",
      records: 3,
      builds: 2,
      role: "pattern",
      restriction_type: null,
    },
    {
      slug: "funnel",
      name: "Funnel",
      records: 1,
      builds: 1,
      role: "pattern",
      restriction_type: null,
    },
    {
      slug: "flush",
      name: "Flush",
      records: 2,
      builds: 1,
      role: "restriction",
      restriction_type: "wiring-placement",
    },
  ],
  creators: [
    { id: 1, name: "Alice", records: 2, builds: 2 },
    { id: 2, name: "Bob", records: 1, builds: 1 },
  ],
};

const query = (search: string) =>
  recordsFilterQuery(readRecordsState("Java", new URLSearchParams(search)));

it("asks the API for any chosen pattern unless the visitor wants all of them", () => {
  expect(query("pattern=regular&pattern=funnel")).toMatchObject({
    any_pattern_slug: ["regular", "funnel"],
    tag_slug: undefined,
  });
  expect(query("pattern=regular&pattern=funnel&pattern_match=all&tag=silent")).toMatchObject({
    any_pattern_slug: undefined,
    tag_slug: ["regular", "funnel", "silent"],
  });
});

it("lets chosen restrictions override unrestricted and ignores a malformed creator", () => {
  expect(query("restrictions=none")).toMatchObject({ unrestricted: true });
  expect(query("restrictions=none&restriction=flush&creator=2x")).toMatchObject({
    unrestricted: undefined,
    tag_slug: ["flush"],
    creator_name_id: undefined,
  });
  // Door types only narrow doors.
  expect(query("kind=extender&door_type=Skydoor").door_orientation).toBeUndefined();
});

it("shows each chosen filter on its pill, with a link that clears only that filter", () => {
  const url = new URL(
    "https://catalogue.test/records/java?pattern=regular&pattern_match=all&creator=2&view=grid&page=2",
  );
  render(RecordFilters, { url, state: readRecordsState("Java", url.searchParams), choices });

  expect(screen.getByRole("button", { name: `${m.recordsFilterPattern()} Regular` })).toBeVisible();
  expect(screen.getByRole("button", { name: `${m.recordsFilterCreator()} Bob` })).toBeVisible();
  expect(
    screen.getByRole("link", {
      name: m.recordsFilterClear({ filter: m.recordsFilterPattern() }),
    }),
  ).toHaveAttribute("href", "/records/java?creator=2&view=grid");
  expect(screen.getByRole("link", { name: m.recordsClearFilters() })).toHaveAttribute(
    "href",
    "/records/java?view=grid",
  );
  // One door type has nothing to choose between.
  expect(
    screen.queryByRole("button", { name: new RegExp(`^${m.recordsFilterDoorType()}`) }),
  ).toBeNull();
});

it.each([
  [
    "restrictions=none&door_type=Trapdoor&min_width=3&max_width=3&min_height=3&max_height=3",
    () => [
      `${m.recordsFilterRestrictions()} ${m.recordsFilterUnrestricted()}`,
      `${m.recordsFilterDoorType()} Trapdoor`,
      `${m.recordsFilterOpening()} 3×3`,
    ],
  ],
  [
    "restriction=flush&tag=a&tag=b&tag=c&creator=9&pattern=regular&pattern=funnel&pattern=x",
    () => [
      `${m.recordsFilterRestrictions()} Flush`,
      `${m.recordsTags()} ${m.recordsFilterTagCount({ count: 3 })}`,
      `${m.recordsFilterCreator()} ${m.recordsFilterUnknownCreator()}`,
      `${m.recordsFilterPattern()} ${m.recordsFilterPatternCount({ count: 3 })}`,
    ],
  ],
])("names the chosen values on each pill for %s", (search, pills) => {
  const url = new URL(`https://catalogue.test/records/java?${search}`);
  render(RecordFilters, { url, state: readRecordsState("Java", url.searchParams), choices });
  // Messages need the page locale, which the test setup provides only while a test runs.
  for (const name of pills()) expect(screen.getByRole("button", { name })).toBeVisible();
});

it("offers extender speeds and no door filters on the extender tab", () => {
  const url = new URL("https://catalogue.test/records/java?kind=extender");
  render(RecordFilters, {
    url,
    state: readRecordsState("Java", url.searchParams),
    choices: { ...choices, door_sizes: [], door_orientations: {} },
  });
  expect(
    screen.getByRole("group", { name: m.recordsFilterExtensionTime(), hidden: true }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: new RegExp(`^${m.recordsFilterOpening()}`) }),
  ).toBeNull();
  expect(screen.queryByRole("link", { name: m.recordsClearFilters() })).toBeNull();
});

it("drags across the opening grid, clamps to its edge and submits open-ended bounds once", async () => {
  const url = new URL("https://catalogue.test/records/java?min_height=1");
  const { container } = render(DoorSizeFilter, {
    url,
    size: readRecordsState("Java", url.searchParams).size,
    counts: choices.door_sizes,
  });
  const grid = container.querySelector<HTMLElement>("[data-heat]");
  const start = grid?.querySelector<HTMLElement>('[data-x="1"][data-y="2"]');
  const end = grid?.querySelector<HTMLElement>('[data-x="21"][data-y="1"]');
  const form = grid?.closest("form");
  if (!grid || !start || !end || !form) throw new Error("Missing opening grid");
  vi.spyOn(start, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 10, 10));
  vi.spyOn(end, "getBoundingClientRect").mockReturnValue(new DOMRect(200, 10, 10, 10));
  const submit = vi.spyOn(form, "requestSubmit").mockImplementation(() => undefined);
  grid.setPointerCapture = vi.fn();
  await fireEvent.pointerDown(grid, { pointerType: "touch", clientX: 5, clientY: 5 });
  await fireEvent.pointerUp(grid);
  expect(submit).not.toHaveBeenCalled();
  await fireEvent.pointerMove(grid, { clientX: -1, clientY: 5 });
  await fireEvent.pointerDown(grid, { pointerType: "mouse", clientX: 5, clientY: 5, button: 0 });
  await fireEvent.pointerMove(grid, { clientX: 240, clientY: 25 });
  expect(start).toHaveAttribute("data-chosen");
  expect(end).toHaveAttribute("data-chosen");
  await fireEvent.pointerUp(grid);
  await fireEvent.click(end);
  expect(submit).toHaveBeenCalledTimes(1);
  expect(Object.fromEntries(new FormData(form))).toMatchObject({
    min_width: "1",
    max_width: "",
    min_height: "1",
    max_height: "2",
  });

  await fireEvent.click(start);
  await fireEvent.click(end, { shiftKey: true });
  expect(submit).toHaveBeenCalledTimes(3);
  expect(Object.fromEntries(new FormData(form))).toMatchObject({
    min_width: "1",
    max_width: "",
    min_height: "1",
    max_height: "2",
  });
});
