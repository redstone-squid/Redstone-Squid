<script lang="ts" module>
  import { buildRoute } from "@/navigation/builds";

  /** The page of the build that "#123" names. */
  function numberedBuild(text: string): { id: number; href: string } | undefined {
    const id = Number(/^#(\d+)$/.exec(text.trim())?.[1]);
    return Number.isSafeInteger(id) && id > 0 ? { id, href: buildRoute({ id }).href() } : undefined;
  }

  /** On submitting a search for "#123", open that build instead of the search page. */
  export function openNumberedBuild(event: Event, text: string): void {
    const build = numberedBuild(text);
    if (build === undefined) return;
    event.preventDefault();
    location.assign(build.href);
  }
</script>

<script lang="ts">
  import { createQuery } from "@tanstack/svelte-query";
  import { Debounced } from "runed";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { searchExecute, suggestionsGet } from "@/generated/sdk.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Code from "@/ui/content/Code.svelte";
  import Link from "@/ui/content/Link.svelte";
  import List from "@/ui/data/List.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { pageActions, type Destination } from "@/ui/lib/hotkeys";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import { metadataHref } from "@/features/catalogue/links";
  import { recordHref } from "@/features/catalogue/records/presentation";
  import PeopleResults from "./PeopleResults.svelte";
  import { recentPages } from "./recent-pages";
  import { searchRoute } from "./search-route";
  import SearchResultRow from "./SearchResultRow.svelte";

  /**
   * What the header's search offers for `text`: recently opened builds and records while it is
   * empty, then what the current page's shortcuts do and the site's pages, filtered by name,
   * then matching people, builds and records. Arrow keys move between the search field and every entry
   * in `root`. `onaction` closes the search and runs a page action. Render it on opening, since
   * the page's actions and the pages visited change between openings.
   */
  type Props = {
    commands: Destination[];
    apiBaseUrl: string;
    text: string;
    root: HTMLElement | undefined;
    onaction: (run: () => void) => unknown;
  };
  let { commands, apiBaseUrl, text, root, onaction }: Props = $props();
  type Entry = { label: string; keys: string[] } & (
    { href: string; run?: undefined } | { run: () => void; href?: undefined }
  );
  const shortcuts = document.body.dataset.shortcuts !== "off";
  const typed = $derived(text.trim());
  const recent = recentPages().map((page): Entry => ({ ...page, keys: [] }));
  const actions = pageActions().map(({ key, label, run }): Entry => ({
    label,
    run,
    keys: shortcuts ? [key] : [],
  }));
  const matches = $derived.by<Entry[]>(() => {
    const needle = typed.toLowerCase();
    const named = (entry: { label: string }) => entry.label.toLowerCase().includes(needle);
    const pages = commands.map(({ label, href, key }) => ({
      label,
      href,
      keys: shortcuts && key !== undefined ? ["g", key] : [],
    }));
    const build = numberedBuild(typed);
    return [
      ...(build === undefined
        ? []
        : [{ label: m.submissionBuildNumber({ id: build.id }), href: build.href, keys: [] }]),
      ...(typed === "" ? recent : []),
      ...actions.filter(named),
      ...pages.filter(named),
    ];
  });

  const api = $derived(new BrowserApi(apiBaseUrl));
  const query = new Debounced(() => typed, 150);
  const search = createQuery(
    () => ({
      queryKey: ["quick-search", query.current],
      queryFn: async ({ signal }) =>
        unwrap(
          await searchExecute({
            client: api.client,
            query: { q: query.current, page_size: 8, lenient: true, collapse_variants: true },
            signal,
          }),
        ),
      enabled: query.current !== "",
      staleTime: 60_000,
    }),
    () => pageQueryClient(),
  );
  const peopleSearch = createQuery(
    () => ({
      queryKey: ["quick-search-people", query.current],
      queryFn: async ({ signal }) =>
        unwrap(
          await suggestionsGet({
            client: api.client,
            path: { source: "creator_profiles" },
            query: { q: query.current.slice(0, 200), limit: 3 },
            signal,
          }),
        ),
      enabled: query.current !== "",
      staleTime: 60_000,
    }),
    () => pageQueryClient(),
  );
  // Typing changes the shortcuts immediately. Don't leave links for the old search beside them.
  const current = $derived(typed !== "" && typed === query.current);
  const people = $derived(current ? (peopleSearch.data?.items ?? []) : []);
  const hits = $derived.by(() => {
    if (!current) return [];
    const names = new Set(people.map((person) => person.label));
    return (search.data?.items ?? []).filter(
      (item) =>
        !("metadata" in item) ||
        (metadataHref(item.metadata) !== undefined &&
          // The person's own page says more than the page of builds credited to the name.
          !(item.metadata.metadata_kind === "creator" && names.has(item.metadata.title))),
    );
  });
  const showHits = $derived(hits.length > 0 && !search.isError);
  const seeAllHref = $derived(searchRoute.href({ query: { q: typed } }));
  const status = $derived.by(() => {
    if (typed === "") return "";
    if (!current) return m.quickSearchSearching();
    if (search.isError) return m.quickSearchFailed();
    if (search.isPending) return m.quickSearchSearching();
    const count = people.length + hits.length;
    if (count > 0) return m.quickSearchResults({ count });
    return peopleSearch.isPending ? m.quickSearchSearching() : m.quickSearchNoMatches();
  });

  // Up and down move between the field and the links below it.
  function navigate(event: KeyboardEvent): void {
    if (
      root === undefined ||
      event.isComposing ||
      (event.key !== "ArrowDown" && event.key !== "ArrowUp")
    )
      return;
    const stops = [
      ...root.querySelectorAll<HTMLElement>("input[type=search], a[href], [data-palette-action]"),
    ];
    const index = stops.indexOf(document.activeElement as HTMLElement);
    if (index === -1) return;
    const next = stops[index + (event.key === "ArrowDown" ? 1 : -1)];
    if (next === undefined) return;
    event.preventDefault();
    next.focus();
  }
</script>

<svelte:window onkeydown={navigate} />

<Layout pattern="stack" gap="sm">
  {#if matches.length > 0}
    <ul>
      {#each matches as entry, index (index)}
        <li>
          <Button
            href={entry.href}
            variant="quiet"
            fullWidth
            data-palette-action={entry.run === undefined ? undefined : ""}
            onclick={entry.run === undefined ? undefined : () => onaction(entry.run)}
          >
            <span class="w-full min-w-0 text-start">{entry.label}</span>
            {#each entry.keys as key, position (position)}<Code variant="key">{key}</Code>{/each}
          </Button>
        </li>
      {/each}
    </ul>
  {/if}
  <p
    role="status"
    class={showHits || (people.length > 0 && !search.isError) ? "sr-only" : "text-sm text-fg-muted"}
  >
    {status}
  </p>
  {#if people.length > 0}
    <PeopleResults {people} surface={false} />
  {/if}
  {#if showHits}
    <List label={m.searchTitle()} surface={false}>
      {#each hits as hit ("build" in hit ? `build:${hit.build.id}` : "record" in hit ? recordHref(hit.record) : "span" in hit ? `span:${hit.span.record_id}` : hit.metadata.id)}
        <SearchResultRow {hit} compact />
      {/each}
    </List>
  {/if}
  {#if showHits || people.length > 0}
    <Link href={seeAllHref}>{m.quickSearchSeeAll({ query: query.current })}</Link>
  {/if}
</Layout>
