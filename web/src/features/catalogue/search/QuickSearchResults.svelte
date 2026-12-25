<script lang="ts" module>
  import { buildRoute } from "@/navigation/builds";

  /** The page of the build that "#123" names. */
  function numberedBuild(text: string): { id: number; href: string } | undefined {
    const id = /^#(\d+)$/.exec(text.trim())?.[1];
    return id === undefined ? undefined : { id: Number(id), href: buildRoute({ id }).href() };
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
  import { createQuery, keepPreviousData } from "@tanstack/svelte-query";
  import { Debounced } from "runed";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { searchExecute } from "@/generated/sdk.gen";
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
  import { recentPages } from "./recent-pages";
  import { searchRoute } from "./search-route";
  import SearchResultRow from "./SearchResultRow.svelte";

  /**
   * What the header's search offers for `text`: recently opened builds and records while it is
   * empty, then what the current page's shortcuts do and the site's pages, filtered by name,
   * then matching builds and records. Arrow keys move between the search field and every entry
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
  const recent = recentPages().map((page): Entry => ({ ...page, keys: [] }));
  const actions = pageActions().map(({ key, label, run }): Entry => ({
    label,
    run,
    keys: shortcuts ? [key] : [],
  }));
  const matches = $derived.by<Entry[]>(() => {
    const typed = text.trim().toLowerCase();
    const named = (entry: { label: string }) => entry.label.toLowerCase().includes(typed);
    const pages = commands.map(({ label, href, key }) => ({
      label,
      href,
      keys: key === undefined ? [] : ["g", key],
    }));
    const build = numberedBuild(text);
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
  const query = new Debounced(() => text.trim(), 150);
  const search = createQuery(
    () => ({
      queryKey: ["quick-search", query.current],
      queryFn: async ({ signal }) =>
        unwrap(
          await searchExecute({
            client: api.client,
            query: { q: query.current, page_size: 8, lenient: true },
            signal,
          }),
        ),
      enabled: query.current !== "",
      placeholderData: keepPreviousData,
      staleTime: 60_000,
    }),
    () => pageQueryClient(),
  );
  const hits = $derived(
    query.current === ""
      ? []
      : (search.data?.items ?? []).filter(
          (item) => !("metadata" in item) || metadataHref(item.metadata) !== undefined,
        ),
  );
  const showHits = $derived(hits.length > 0 && !search.isError);
  const seeAllHref = $derived(searchRoute.href({ query: { q: text.trim() } }));
  const status = $derived.by(() => {
    if (query.current === "") return "";
    if (search.isError) return m.quickSearchFailed();
    if (search.isPending) return m.quickSearchSearching();
    return hits.length === 0
      ? m.quickSearchNoMatches()
      : m.quickSearchResults({ count: hits.length });
  });

  // Up and down move between the field and the links below it.
  function navigate(event: KeyboardEvent): void {
    if (root === undefined || (event.key !== "ArrowDown" && event.key !== "ArrowUp")) return;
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
  <p role="status" class={showHits ? "sr-only" : "text-sm text-fg-muted"}>{status}</p>
  {#if showHits}
    <List label={m.searchTitle()} surface={false}>
      {#each hits as hit ("build" in hit ? `build:${hit.build.id}` : "record" in hit ? recordHref(hit.record) : hit.metadata.id)}
        <SearchResultRow {hit} compact />
      {/each}
    </List>
    <Link href={seeAllHref}>{m.quickSearchSeeAll({ query: query.current })}</Link>
  {/if}
</Layout>
