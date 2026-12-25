<script lang="ts">
  import { recentPages } from "./recent-pages";
  import { searchRoute } from "./search-route";
  import Search from "@lucide/svelte/icons/search";
  import { tick } from "svelte";
  import { createQuery, keepPreviousData } from "@tanstack/svelte-query";
  import { Debounced } from "runed";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import SearchResultRow from "./SearchResultRow.svelte";
  import { metadataHref, recordHref } from "./presentation";
  import { searchExecute } from "@/generated/sdk.gen";
  import * as m from "@/locales/messages.gen";
  import { buildRoute } from "@/navigation/builds";
  import Button from "@/ui/actions/Button.svelte";
  import Code from "@/ui/content/Code.svelte";
  import Link from "@/ui/content/Link.svelte";
  import List from "@/ui/data/List.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { pageActions, type Destination } from "@/ui/lib/hotkeys";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import Dialog from "@/ui/overlays/Dialog.svelte";

  /**
   * Recently opened builds and records, what the current page's shortcuts do, and the site's
   * pages, filtered by name, followed by the builds and records that match as the visitor types.
   * "#123" offers that build. Enter opens the first of these, or the full search page when none
   * matches. Arrow keys move between the field and every entry.
   */
  type Props = {
    commands: Destination[];
    apiBaseUrl: string;
  };
  let { commands, apiBaseUrl }: Props = $props();
  let open = $state(false);
  let value = $state("");
  let trigger: HTMLElement | undefined;
  let body = $state<HTMLElement>();
  type Entry = { label: string; keys: string[] } & (
    { href: string; run?: undefined } | { run: () => void; href?: undefined }
  );
  // Read on opening, since the page's actions and the pages visited change between openings.
  let recent = $state.raw<Entry[]>([]);
  let actions = $state.raw<Entry[]>([]);
  const matches = $derived.by<Entry[]>(() => {
    const text = value.trim().toLowerCase();
    const named = (entry: { label: string }) => entry.label.toLowerCase().includes(text);
    const pages = commands.map(({ label, href, key }) => ({
      label,
      href,
      keys: key === undefined ? [] : ["g", key],
    }));
    const id = /^#(\d+)$/.exec(text)?.[1];
    return [
      ...(id === undefined
        ? []
        : [
            {
              label: m.submissionBuildNumber({ id: Number(id) }),
              href: buildRoute({ id }).href(),
              keys: [],
            },
          ]),
      ...(text === "" ? recent : []),
      ...actions.filter(named),
      ...pages.filter(named),
    ];
  });

  async function choose(entry: Entry): Promise<void> {
    if (entry.href !== undefined) {
      location.assign(entry.href);
      return;
    }
    // The action may open another dialog or move focus, so this one goes first.
    open = false;
    await tick();
    setTimeout(entry.run);
  }

  export function show(from?: HTMLElement): void {
    if (open) return;
    trigger = from;
    value = "";
    recent = recentPages().map((page) => ({ ...page, keys: [] }));
    const shortcuts = document.body.dataset.shortcuts !== "off";
    actions = pageActions().map(({ key, label, run }) => ({
      label,
      run,
      keys: shortcuts ? [key] : [],
    }));
    open = true;
  }

  const api = $derived(new BrowserApi(apiBaseUrl));
  const query = new Debounced(() => value.trim(), 150);
  const search = createQuery(
    () => ({
      queryKey: ["command-palette", query.current],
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
  const seeAllHref = $derived(searchRoute.href({ query: { q: value.trim() } }));
  const status = $derived.by(() => {
    if (query.current === "") return "";
    if (search.isError) return m.commandPaletteFailed();
    if (search.isPending) return m.commandPaletteSearching();
    return hits.length === 0
      ? m.commandPaletteNoMatches()
      : m.commandPaletteResults({ count: hits.length });
  });

  function onFieldKeydown(event: KeyboardEvent): void {
    if (event.key !== "Enter" || event.isComposing || event.altKey || event.ctrlKey) return;
    // eslint-disable-next-line unicorn/prefer-keyboard-event-key, @typescript-eslint/no-deprecated -- Safari can clear isComposing before the confirming keydown.
    if (event.metaKey || event.keyCode === 229) return;
    // Hits arrive while the visitor types, so Enter never depends on them.
    // An empty field reopens the last build or record, and never runs an action.
    const [first] = value.trim() === "" ? recent : matches;
    event.preventDefault();
    if (first !== undefined) void choose(first);
    else if (value.trim() !== "") location.assign(seeAllHref);
  }

  // Up and down move between the field and the links below it.
  function navigate(event: KeyboardEvent): void {
    if (!open || body === undefined || (event.key !== "ArrowDown" && event.key !== "ArrowUp"))
      return;
    const stops = [
      ...body.querySelectorAll<HTMLElement>("input[type=search], a[href], [data-palette-action]"),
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

<Dialog
  bind:open
  title={m.commandPaletteTitle()}
  closeLabel={m.commandPaletteClose()}
  returnFocus={() => trigger}
>
  <div bind:this={body}>
    <Layout pattern="stack" gap="sm">
      <TextField
        type="search"
        icon={Search}
        label={m.commandPaletteFilter()}
        labelVisibility="hidden"
        placeholder={m.commandPaletteFilter()}
        width="full"
        bind:value
        onkeydown={onFieldKeydown}
      />
      {#if matches.length > 0}
        <ul>
          {#each matches as entry, index (index)}
            <li>
              <Button
                href={entry.href}
                variant="quiet"
                fullWidth
                data-palette-action={entry.run === undefined ? undefined : ""}
                onclick={entry.run === undefined ? undefined : () => void choose(entry)}
              >
                <span class="w-full min-w-0 text-start">{entry.label}</span>
                {#each entry.keys as key, position (position)}<Code variant="key">{key}</Code
                  >{/each}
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
        <Link href={seeAllHref}>{m.commandPaletteSeeAll({ query: query.current })}</Link>
      {/if}
    </Layout>
  </div>
</Dialog>
