import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import { delay, http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import RecordFilters from "@/features/catalogue/records/RecordFilters.svelte";
import { readRecordsState, recordsFilterQuery } from "@/features/catalogue/records/records-route";
import type { RecordCategoryChoices } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { restrictionTypeLabel } from "@/locales/vocabulary.gen";
import { pageQueryClient } from "@/ui/lib/query-client";

const apiBaseUrl = "https://api.test";
const server = setupServer();
beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(() => {
  server.resetHandlers();
  // Every island on a page shares one client, so choices would carry over between tests.
  pageQueryClient().clear();
});
afterAll(() => server.close());

const choices: RecordCategoryChoices = {
  series_criterion: "smallest",
  criteria: [],
  openings: ["1x1", "nxn"],
  door_orientations: ["Door"],
  extender_directions: [],
  extender_lengths: [],
  flights: [],
  patterns: [
    { value: "regular", name: "Regular", pattern_group: "door_block_arrangement" },
    { value: "funnel", name: "Funnel", pattern_group: "door_block_arrangement" },
    { value: "bar", name: "Bar", pattern_group: "door_block_arrangement" },
    { value: "lamp", name: "Lamp", pattern_group: "door_block_composition" },
  ],
  restrictions: [{ value: "flush", name: "Flush", restriction_type: "wiring-placement" }],
  tags: [{ value: "silent", name: "Silent", restriction_type: null }],
  creators: [
    { value: "1", name: "Alice", restriction_type: null },
    { value: "2", name: "Bob", restriction_type: null },
  ],
  attachments: ["image", "schematic"],
};

const query = (search: string) =>
  recordsFilterQuery(readRecordsState("Java", new URLSearchParams(search)));

/** Render the filters of `/records/java?search`, with the API answering `answer` for choices. */
function renderFilters(search: string, answer: RecordCategoryChoices = choices) {
  server.use(http.get(`${apiBaseUrl}/v1/records/choices`, () => HttpResponse.json(answer)));
  const url = new URL(`https://catalogue.test/records/java?${search}`);
  render(RecordFilters, { url, state: readRecordsState("Java", url.searchParams), apiBaseUrl });
}

it("submits the latest typed query with the active filters and starts on page one", async () => {
  server.use(http.get(`${apiBaseUrl}/v1/records/choices`, () => HttpResponse.json(choices)));
  const url = new URL("https://catalogue.test/records/java?view=table&tag=silent&page=2");
  render(RecordFilters, {
    url,
    state: readRecordsState("Java", url.searchParams),
    apiBaseUrl,
    searchable: true,
  });
  const input = screen.getByRole<HTMLInputElement>("searchbox", { name: m.recordsSearch() });
  const form = input.form;
  if (!form) throw new Error("Missing records search form");
  const submit = vi.spyOn(form, "requestSubmit").mockImplementation(() => undefined);
  await fireEvent.input(input, { target: { value: "sli" } });
  await fireEvent.input(input, { target: { value: "slime criterion:smallest" } });
  expect(submit).not.toHaveBeenCalled();
  await fireEvent.focusOut(input);
  expect(submit).toHaveBeenCalledOnce();
  expect(Object.fromEntries(new FormData(form))).toEqual({
    view: "table",
    tag: "silent",
    q: "slime criterion:smallest",
  });
});

it("keeps size bounds across kinds and sends timings for that kind", () => {
  const values = query(
    "kind=extender&width_min=1&volume_max=240&retraction_reset_time_min=0&opening_reset_time_max=3",
  );
  expect(values).toMatchObject({ width_min: 1, volume_max: 240, retraction_reset_time_min: 0 });
  expect(values).not.toHaveProperty("opening_reset_time_max");
});

it("asks the API for any chosen pattern unless the visitor wants all of them", () => {
  expect(query("pattern=regular&pattern=funnel")).toMatchObject({
    pattern_slug: ["regular", "funnel"],
    tag_slug: undefined,
  });
  expect(query("pattern=regular&pattern=funnel&pattern_match=all&tag=silent")).toMatchObject({
    pattern_slug: ["regular", "funnel"],
    pattern_match: "all",
    tag_slug: ["silent"],
  });
});

it("asks for records by any chosen creator unless the visitor wants all of them", () => {
  expect(query("creator=1&creator=2")).toMatchObject({
    creator_name_id: [1, 2],
    creator_match: undefined,
  });
  expect(query("creator=1&creator=2&creator_match=all").creator_match).toBe("all");
  expect(query("creator=1&creator_match=exact").creator_match).toBe("exact");
  expect(query("pattern=funnel&pattern_match=exact").pattern_match).toBe("exact");
});

it("asks for every chosen restriction by default, and exactly none for unrestricted", () => {
  expect(query("restriction=flush&tag=silent&creator=2x")).toMatchObject({
    restriction_slug: ["flush"],
    restriction_match: undefined,
    tag_slug: ["silent"],
    creator_name_id: undefined,
  });
  expect(query("restriction=flush&restriction_match=any").restriction_match).toBe("any");
  expect(query("restriction_match=exact")).toMatchObject({
    restriction_slug: undefined,
    restriction_match: "exact",
  });
  expect(query("restriction_match=any").restriction_match).toBeUndefined();
  // Door types only narrow doors.
  expect(query("kind=extender&door_type=skydoor").door_orientation).toBeUndefined();
});

it("shows each chosen filter on its pill, with a link that clears only that filter", async () => {
  renderFilters("pattern=bar&creator=2&view=table&page=2");

  expect(
    await screen.findByRole("button", { name: `${m.recordsFilterOtherPatterns()} Bar` }),
  ).toBeVisible();
  expect(screen.getByRole("button", { name: `${m.recordsFilterCreator()} Bob` })).toBeVisible();
  expect(
    screen.getByRole("link", {
      name: m.recordsFilterClear({ filter: m.recordsFilterOtherPatterns() }),
    }),
  ).toHaveAttribute("href", "/records/java?creator=2&view=table");
  expect(screen.getByRole("link", { name: m.recordsClearFilters() })).toHaveAttribute(
    "href",
    "/records/java?view=table",
  );
});

it.each([
  [
    "restriction_match=exact&opening=3-5x4",
    () => [
      `${m.recordsFilterLocation()} ${m.recordsFilterNone()}`,
      `${m.doorOpeningOther()} 3-5×4`,
    ],
  ],
  [
    "restriction=flush&tag=a&tag=b&tag=c&creator=9&pattern=regular&pattern=funnel&pattern=x",
    () => [
      `${restrictionTypeLabel("wiring-placement") ?? ""} Flush`,
      `${m.recordsTags()} ${m.recordsFilterTagCount({ count: 3 })}`,
      `${m.recordsFilterCreator()} ${m.recordsFilterUnknownCreator()}`,
      `${m.recordsFilterOtherPatterns()} x`,
    ],
  ],
  [
    "creator=1&creator=2&pattern=regular&pattern=funnel",
    () => [
      `${m.recordsFilterCreator()} Alice or Bob`,
      `${m.recordsFilterOtherPatterns()} ${m.recordsFilterMatchAny()}`,
    ],
  ],
])("names the chosen values on each pill for %s", async (search, pills) => {
  renderFilters(search);
  // Messages need the page locale, which the test setup provides only while a test runs.
  for (const name of pills()) expect(await screen.findByRole("button", { name })).toBeVisible();
});

it("offers no door filters on the extender tab", () => {
  renderFilters("kind=extender", { ...choices, openings: [], door_orientations: [] });
  expect(screen.queryByRole("navigation", { name: m.doorOpeningLabel() })).toBeNull();
  expect(screen.queryByRole("link", { name: m.recordsClearFilters() })).toBeNull();
});

it("asks for every kind's choices and offers no door filters on the All tab", async () => {
  const asked: URL[] = [];
  server.use(
    http.get(`${apiBaseUrl}/v1/records/choices`, ({ request }) => {
      asked.push(new URL(request.url));
      return HttpResponse.json(choices);
    }),
  );
  const url = new URL("https://catalogue.test/records/java?kind=all");
  render(RecordFilters, { url, state: readRecordsState("Java", url.searchParams), apiBaseUrl });

  await expect.poll(() => asked.length).toBe(1);
  expect(asked[0]?.searchParams.has("build_kind")).toBe(false);
  expect(screen.queryByRole("navigation", { name: m.doorOpeningLabel() })).toBeNull();
  expect(screen.queryByRole("navigation", { name: m.recordsFilterDoorType() })).toBeNull();
});

it("shows the chosen filters before the choices arrive", () => {
  server.use(
    http.get(`${apiBaseUrl}/v1/records/choices`, async () => {
      await delay("infinite");
      return HttpResponse.json(choices);
    }),
  );
  const url = new URL("https://catalogue.test/records/java?tag=silent&opening=3x3");
  render(RecordFilters, { url, state: readRecordsState("Java", url.searchParams), apiBaseUrl });

  // A chosen tag is named by its slug until the choices name it.
  expect(screen.getByRole("button", { name: `${m.recordsTags()} silent` })).toBeVisible();
  expect(
    screen.getByRole("link", { name: m.recordsFilterClear({ filter: m.recordsTags() }) }),
  ).toHaveAttribute("href", "/records/java?opening=3x3");
  const sizes = screen.getByRole("navigation", { name: m.doorOpeningLabel() });
  expect(within(sizes).getByRole("link", { name: "3×3" })).toHaveAttribute("aria-current", "true");
  expect(
    screen.getByRole("button", { name: `${m.recordsFilterCreator()} ${m.recordsFilterAny()}` }),
  ).toBeVisible();
  expect(screen.getAllByText(m.recordsFilterLoading())).not.toHaveLength(0);
});

it("adds and removes a popular restriction, back to the plain address", async () => {
  const assumed = "restriction=not-locational&restriction=not-directional";
  renderFilters("page=2");
  const popular = await screen.findByRole("navigation", { name: m.recordsPopular() });
  expect(within(popular).getByRole("link", { name: m.recordsFullSeamless() })).toHaveAttribute(
    "href",
    `/records/java?${assumed}&restriction=full-seamless&restriction_match=exact`,
  );
  expect(
    screen.getByRole("button", {
      name: `${m.recordsFilterLocation()} ${m.recordsFilterDefaultsShort()}`,
    }),
  ).toBeVisible();
  cleanup();

  renderFilters(`${assumed}&restriction=full-seamless&restriction_match=exact`);
  const picked = screen.getByRole("link", { name: m.recordsFullSeamless() });
  expect(picked).toHaveAttribute("aria-current", "true");
  expect(picked).toHaveAttribute("href", "/records/java");
});

it("combines pictured patterns, and swaps those a door can't have together", async () => {
  renderFilters("pattern=bar");
  await screen.findByRole("button", { name: `${m.recordsFilterOtherPatterns()} Bar` });
  const picture = (name: string) => screen.getByRole("link", { name });
  expect(picture("Lamp")).toHaveAttribute(
    "href",
    "/records/java?pattern=bar&pattern=lamp&pattern_match=all",
  );
  expect(picture("Funnel")).toHaveAttribute("href", "/records/java?pattern=funnel");
});

it("keeps pills and options in place when the other filters rule them out", async () => {
  renderFilters("pattern=regular", {
    ...choices,
    patterns: choices.patterns.map((option) => ({ ...option, available: false })),
    restrictions: choices.restrictions.map((option) => ({ ...option, available: false })),
  });
  const option = (name: string) => screen.getByRole("checkbox", { name, hidden: true });
  await waitFor(() => expect(option("Funnel")).toBeDisabled());
  // A chosen option stays enabled so it can be unchecked.
  expect(option("Regular")).toBeEnabled();
  expect(option("Flush")).toBeDisabled();
  // The pattern panel and the four restriction panels say why nothing can be chosen.
  expect(screen.getAllByText(m.recordsFilterNoneLeft())).toHaveLength(5);
});
