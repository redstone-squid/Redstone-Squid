<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import { createQuery, keepPreviousData } from "@tanstack/svelte-query";
  import { Debounced } from "runed";
  import { ApiError, unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import BuildRow from "./BuildRow.svelte";
  import RecordRow from "./RecordRow.svelte";
  import { recordHref } from "./presentation";
  import { searchExecute } from "@/generated/sdk.gen";
  import type { BuildSearchResult, RecordSearchResult } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import List from "@/ui/data/List.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import Dialog from "@/ui/overlays/Dialog.svelte";

  /**
   * Site pages filtered by name, followed by the builds and records that match as the visitor
   * types. Enter opens the first matching page, or the full search page when no page matches.
   * Arrow keys move between the field and every link.
   */
  type Props = {
    commands: { label: string; href: string }[];
    apiBaseUrl: string;
    searchHref: string;
  };
  let { commands, apiBaseUrl, searchHref }: Props = $props();
  let open = $state(false);
  let value = $state("");
  let trigger: HTMLElement | undefined;
  let body = $state<HTMLElement>();
  const matches = $derived(
    commands.filter(({ label }) => label.toLowerCase().includes(value.trim().toLowerCase())),
  );

  export function show(from?: HTMLElement): void {
    if (open) return;
    trigger = from;
    value = "";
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
            query: { q: query.current, page_size: 8 },
            signal,
          }),
        ),
      enabled: query.current !== "",
      placeholderData: keepPreviousData,
      staleTime: 60_000,
    }),
    () => pageQueryClient(),
  );
  // Tag, creator and version hits have no link target yet (docs/plans/web-components/api-gaps.md, item 61).
  const hits = $derived(
    query.current === ""
      ? []
      : (search.data?.items ?? []).filter(
          (item): item is BuildSearchResult | RecordSearchResult => !("metadata" in item),
        ),
  );
  const showHits = $derived(hits.length > 0 && !search.isError);
  const seeAllHref = $derived(`${searchHref}?${new URLSearchParams({ q: query.current })}`);
  const status = $derived.by(() => {
    if (query.current === "") return "";
    if (search.isError)
      return search.error instanceof ApiError && search.error.status === 400
        ? search.error.message
        : m.commandPaletteFailed();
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
    const first = matches[0]?.href ?? (value.trim() === "" ? undefined : seeAllHref);
    if (first === undefined) return;
    event.preventDefault();
    location.assign(first);
  }

  // Up and down move between the field and the links below it.
  function navigate(event: KeyboardEvent): void {
    if (!open || body === undefined || (event.key !== "ArrowDown" && event.key !== "ArrowUp"))
      return;
    const stops = [...body.querySelectorAll<HTMLElement>("input[type=search], a[href]")];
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
          {#each matches as command (command.href)}
            <li>
              <Button href={command.href} variant="quiet" fullWidth>
                <span class="w-full text-start">{command.label}</span>
              </Button>
            </li>
          {/each}
        </ul>
      {/if}
      <p role="status" class={showHits ? "sr-only" : "text-sm text-fg-muted"}>{status}</p>
      {#if showHits}
        <List label={m.searchTitle()} surface={false}>
          {#each hits as hit ("build" in hit ? `build:${hit.build.id}` : recordHref(hit.record))}
            {#if "build" in hit}
              <BuildRow build={hit.build} density="compact" />
            {:else}
              <RecordRow
                record={{
                  record_id: hit.record.record_id,
                  catalogue_name: hit.record.catalogue_name,
                  edition: hit.record.edition,
                  holders: hit.record.holders,
                }}
                version={hit.record.release?.version_id}
              />
            {/if}
          {/each}
        </List>
        <Link href={seeAllHref}>{m.commandPaletteSeeAll({ query: query.current })}</Link>
      {/if}
    </Layout>
  </div>
</Dialog>
