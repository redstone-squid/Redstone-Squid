import { fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import { afterEach, expect, it, vi } from "vitest";
import QuickSearchDialog from "@/features/catalogue/search/QuickSearchDialog.svelte";
import SearchPage from "@/features/catalogue/search/SearchPage.svelte";
import { readSearchState } from "@/features/catalogue/search/search-route";
import type { SearchResultPage } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import * as workbenchMessages from "@/locales/messages-workbench.gen";
import { buildFixtures, recordFixtures } from "@/workbench/fixtures";

function searchResults(): SearchResultPage {
  const [build] = buildFixtures();
  // A record at a release, so its link keeps that release.
  const record = recordFixtures()[1];
  if (!build || !record) throw new Error("Search needs a build and a record fixture.");
  return {
    normalized_query: "door",
    expression: null,
    filters: [],
    total: 3,
    total_is_bounded: false,
    next: null,
    prev: null,
    counts: { all: 3, builds: 1, records: 1, metadata: 1 },
    items: [
      {
        score: 1,
        build,
        evidence: [
          {
            field: "creator",
            text: "红石猫",
            spans: [[0, 2]],
            query_term: "红石",
            method: "substring",
          },
          {
            field: "title",
            text: "🤖 ５×５无缝活塞门",
            spans: [[7, 10]],
            query_term: "活塞门",
            method: "substring",
            locale: "zh-CN",
          },
          {
            field: "restriction",
            text: "Seamless",
            spans: [[0, 8]],
            query_term: "seemless",
            method: "fuzzy",
            close: true,
          },
        ],
      },
      {
        score: 1,
        record: { ...record, build_id: build.id, metrics: record.metrics ?? {} },
      },
      {
        score: 1,
        metadata: {
          id: "tag:1",
          title: "Seamless",
          description: null,
          aliases: [],
          metadata_kind: "showcase",
          slug: "seamless",
        },
      },
    ],
  };
}
const props = {
  url: new URL("https://catalogue.test/search?q=door&type=builds&page=2"),
  query: "door",
  scope: "builds" as const,
  nextHref: null,
  prevHref: null,
  baseline: { id: 1, name: "Slime", opposite: "Slimeless", aliases: [], kinds: [] },
};
afterEach(() => vi.unstubAllGlobals());

it("changes search scope, keeps the query and drops the old page", () => {
  render(SearchPage, { ...props, results: searchResults() });
  const list = screen.getByRole("list", { name: m.searchResults() });
  expect(list.children).toHaveLength(3);
  const [build] = within(list).getAllByRole("listitem");
  if (!build) throw new Error("Missing build search result.");
  expect(
    within(build)
      .getAllByRole("mark")
      .map((mark) => mark.textContent),
  ).toEqual(["红石", "活塞门", "Seamless"]);
  expect(within(build).getByText("活塞门").closest("[lang]")).toHaveAttribute("lang", "zh-CN");
  expect(build).toHaveTextContent("seemless → Seamless");
  expect(within(list).getByRole("link", { name: "Seamless" })).toHaveAttribute(
    "href",
    "/tags/seamless",
  );
  expect(
    within(list).getByRole("link", { name: workbenchMessages.storySmallestIris() }),
  ).toHaveAttribute("href", "/records/java/902-smallest-iris-door?version=1.21.7");
  const tabs = screen.getByRole("navigation", { name: m.searchScopes() });
  expect(within(tabs).getByRole("link", { name: new RegExp(m.navRecords()) })).toHaveAttribute(
    "href",
    "/search?q=door&type=records",
  );
  expect(screen.getByRole("link", { name: /Slimeless/ })).toHaveAttribute(
    "href",
    "/search?q=door+NOT+restriction%3A%22Slime%22&type=builds",
  );
  expect(readSearchState(new URLSearchParams("type=records")).scope).toBe("records");
  expect(readSearchState(new URLSearchParams("type=anything")).scope).toBe("all");
});

it("distinguishes an untouched search from an empty scoped result", async () => {
  const { rerender } = render(SearchPage, {
    ...props,
    scope: "all",
    results: null,
    query: "",
    baseline: undefined,
  });
  expect(screen.getByText(m.searchStartTitle())).toBeInTheDocument();
  await rerender({ ...props, results: { ...searchResults(), items: [], total: 0, counts: null } });
  expect(screen.getByRole("link", { name: m.searchEverything() })).toHaveAttribute(
    "href",
    "/search?q=door",
  );
});

/** Answer the people lookup with `people`, and the catalogue search with `results`. */
function stubSearch(results: () => Response, people: { value: string; label: string }[] = []) {
  const fetch = vi.fn((request: Request) =>
    Promise.resolve(
      new URL(request.url).pathname.endsWith("/suggest/creator_profiles")
        ? Response.json({ items: people })
        : results(),
    ),
  );
  vi.stubGlobal("fetch", fetch);
}

const commands = [{ label: "Browse records", href: "/records" }];
function openSearch() {
  const { component } = render(QuickSearchDialog, {
    commands,
    apiBaseUrl: "https://api.test",
  });
  (component as { show: () => void }).show();
  return screen.findByRole("searchbox");
}

it("filters pages and cycles keyboard focus through matching destinations", async () => {
  stubSearch(() => Response.json(searchResults()), [{ value: "account-1", label: "Doorsmith" }]);
  const input = await openSearch();
  input.focus();
  await fireEvent.keyDown(input, { key: "ArrowUp" });
  expect(input).toHaveFocus();
  await fireEvent.keyDown(input, { key: "ArrowDown" });
  expect(screen.getByRole("link", { name: "Browse records" })).toHaveFocus();
  await fireEvent.keyDown(window, { key: "ArrowUp" });
  expect(input).toHaveFocus();
  await fireEvent.input(input, { target: { value: "door" } });
  const hits = await screen.findByRole("list", { name: m.searchTitle() });
  expect(within(hits).getAllByRole("listitem")).toHaveLength(3);
  expect(within(hits).getByRole("link", { name: "Seamless" })).toHaveAttribute(
    "href",
    "/tags/seamless",
  );
  expect(screen.queryByText("Browse records")).toBeNull();
  expect(
    screen.getByRole("link", { name: m.quickSearchSeeAll({ query: "door" }) }),
  ).toHaveAttribute("href", "/search?q=door");
  const people = await screen.findByRole("list", { name: m.searchPeople() });
  expect(within(people).getByRole("link", { name: "Doorsmith" })).toHaveAttribute(
    "href",
    "/creators/account-1",
  );
});

it.each([
  [200, { items: [] }, m.quickSearchNoMatches("en")],
  [403, { status: 403, title: "Forbidden" }, m.quickSearchFailed("en")],
] as const)("announces the search response for HTTP %i", async (status, data, message) => {
  stubSearch(() => Response.json(data, { status }));
  const input = await openSearch();
  await fireEvent.input(input, { target: { value: `query-${String(status)}` } });
  await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(message));
  expect(screen.queryByRole("list", { name: m.searchTitle() })).toBeNull();
});
