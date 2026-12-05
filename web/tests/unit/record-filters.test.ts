import { render, screen } from "@testing-library/svelte";
import { expect, it } from "vitest";
import RecordFilters from "@/features/catalogue/RecordFilters.svelte";
import { readRecordsState, recordsFilterQuery } from "@/features/catalogue/records-route";
import type { RecordCategoryChoices } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

const choices: RecordCategoryChoices = {
  criteria: [],
  openings: ["1x1", "nxn"],
  door_orientations: ["Door"],
  patterns: [
    { value: "regular", name: "Regular", restriction_type: null },
    { value: "funnel", name: "Funnel", restriction_type: null },
  ],
  restrictions: [{ value: "flush", name: "Flush", restriction_type: "wiring-placement" }],
  tags: [{ value: "silent", name: "Silent", restriction_type: null }],
  creators: [
    { value: "1", name: "Alice", restriction_type: null },
    { value: "2", name: "Bob", restriction_type: null },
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
    "restrictions=none&door_type=Trapdoor&opening=3x3",
    () => [
      `${m.recordsFilterRestrictions()} ${m.recordsFilterUnrestricted()}`,
      `${m.recordsFilterDoorType()} Trapdoor`,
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

it("offers no door filters on the extender tab", () => {
  const url = new URL("https://catalogue.test/records/java?kind=extender");
  render(RecordFilters, {
    url,
    state: readRecordsState("Java", url.searchParams),
    choices: { ...choices, openings: [], door_orientations: [] },
  });
  expect(screen.queryByRole("searchbox", { name: m.doorOpeningLabel() })).toBeNull();
  expect(screen.queryByRole("link", { name: m.recordsClearFilters() })).toBeNull();
});

it("hides a pill with nothing to choose and no chosen value", () => {
  const url = new URL("https://catalogue.test/records/java?tag=silent");
  render(RecordFilters, {
    url,
    state: readRecordsState("Java", url.searchParams),
    choices: { ...choices, patterns: choices.patterns.slice(0, 1), restrictions: [], tags: [] },
  });
  const pill = (label: string) => screen.queryByRole("button", { name: new RegExp(`^${label}`) });
  expect(pill(m.recordsFilterPattern())).toBeNull();
  expect(pill(m.recordsFilterRestrictions())).toBeNull();
  expect(pill(m.recordsFilterCreator())).toBeVisible();
  // A chosen tag keeps its pill, named by its slug once no record carries it.
  expect(screen.getByRole("button", { name: `${m.recordsTags()} silent` })).toBeVisible();
});
