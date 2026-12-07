import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";
import { delay, http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import RecordFilters from "@/features/catalogue/RecordFilters.svelte";
import { readRecordsState, recordsFilterQuery } from "@/features/catalogue/records-route";
import type { RecordCategoryChoices } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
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

/** Render the filters of `/records/java?search`, with the API answering `answer` for choices. */
function renderFilters(search: string, answer: RecordCategoryChoices = choices) {
  server.use(http.get(`${apiBaseUrl}/v1/records/choices`, () => HttpResponse.json(answer)));
  const url = new URL(`https://catalogue.test/records/java?${search}`);
  render(RecordFilters, { url, state: readRecordsState("Java", url.searchParams), apiBaseUrl });
}

it("submits the latest typed query with the active filters and starts on page one", async () => {
  server.use(http.get(`${apiBaseUrl}/v1/records/choices`, () => HttpResponse.json(choices)));
  const url = new URL("https://catalogue.test/records/java?view=grid&tag=silent&page=2");
  render(RecordFilters, {
    url,
    state: readRecordsState("Java", url.searchParams),
    apiBaseUrl,
    searchable: true,
  });
  const input = screen.getByRole<HTMLInputElement>("searchbox", { name: m.navSearch() });
  const form = input.form;
  if (!form) throw new Error("Missing records search form");
  const submit = vi.spyOn(form, "requestSubmit").mockImplementation(() => undefined);
  await fireEvent.input(input, { target: { value: "sli" } });
  await fireEvent.input(input, { target: { value: "slime criterion:smallest" } });
  await waitFor(() => expect(submit).toHaveBeenCalledTimes(1));
  expect(Object.fromEntries(new FormData(form))).toEqual({
    view: "grid",
    tag: "silent",
    q: "slime criterion:smallest",
  });
});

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

it("asks for records by any chosen creator unless the visitor wants all of them", () => {
  expect(query("creator=1&creator=2")).toMatchObject({
    creator_name_id: [1, 2],
    creator_match: undefined,
  });
  expect(query("creator=1&creator=2&creator_match=all").creator_match).toBe("all");
  // With one creator, any and all are the same question.
  expect(query("creator=1&creator_match=all").creator_match).toBeUndefined();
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

it("shows each chosen filter on its pill, with a link that clears only that filter", async () => {
  renderFilters("pattern=regular&pattern_match=all&creator=2&view=grid&page=2");

  expect(
    await screen.findByRole("button", { name: `${m.recordsFilterPattern()} Regular` }),
  ).toBeVisible();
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
  [
    "creator=1&creator=2&pattern=regular&pattern=funnel&pattern_match=all",
    () => [
      `${m.recordsFilterCreator()} Alice or Bob`,
      `${m.recordsFilterPattern()} Regular and Funnel`,
    ],
  ],
])("names the chosen values on each pill for %s", async (search, pills) => {
  renderFilters(search);
  // Messages need the page locale, which the test setup provides only while a test runs.
  for (const name of pills()) expect(await screen.findByRole("button", { name })).toBeVisible();
});

it("offers no door filters on the extender tab", () => {
  renderFilters("kind=extender", { ...choices, openings: [], door_orientations: [] });
  expect(screen.queryByRole("searchbox", { name: m.doorOpeningLabel() })).toBeNull();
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
  expect(screen.queryByRole("searchbox", { name: m.doorOpeningLabel() })).toBeNull();
  expect(
    screen.queryByRole("button", { name: new RegExp(`^${m.recordsFilterDoorType()}`) }),
  ).toBeNull();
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
  expect(screen.getByRole("searchbox", { name: m.doorOpeningLabel() })).toHaveValue("3x3");
  expect(
    screen.getByRole("button", { name: `${m.recordsFilterCreator()} ${m.recordsFilterAny()}` }),
  ).toBeVisible();
  expect(screen.getAllByText(m.recordsFilterLoading())).not.toHaveLength(0);
});

it("hides a pill with nothing to choose and no chosen value", async () => {
  renderFilters("tag=silent", {
    ...choices,
    patterns: choices.patterns.slice(0, 1),
    restrictions: [],
    tags: [],
  });
  const pill = (label: string) => screen.queryByRole("button", { name: new RegExp(`^${label}`) });
  expect(await screen.findByRole("button", { name: `${m.recordsTags()} silent` })).toBeVisible();
  await expect.poll(() => pill(m.recordsFilterPattern())).toBeNull();
  expect(pill(m.recordsFilterRestrictions())).toBeNull();
  expect(pill(m.recordsFilterCreator())).toBeVisible();
  // A chosen tag keeps its pill, named by its slug once no record carries it.
  expect(screen.getByRole("button", { name: `${m.recordsTags()} silent` })).toBeVisible();
});
