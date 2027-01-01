<script lang="ts">
  import BookX from "@lucide/svelte/icons/book-x";
  import Blocks from "@lucide/svelte/icons/blocks";
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Table from "@lucide/svelte/icons/table";
  import type { ComponentProps, Snippet } from "svelte";
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import { oneOf } from "@/navigation/query";
  import { defineRoute } from "@/navigation/route";
  import Button from "@/ui/actions/Button.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import BuildCard from "./BuildCard.svelte";
  import BuildTable from "./BuildTable.svelte";
  import {
    buildsFields,
    sortName,
    sortsFor,
    type BuildSort,
    type BuildsState,
    type BuildView,
  } from "./builds-route";
  import {
    BUILD_KINDS,
    narrows,
    NO_FILTERS,
    writeCatalogueFilters,
  } from "@/features/catalogue/filters/catalogue-filters";

  /**
   * Builds to browse: kind tabs, the `filters` bar (`BuildFilters`), then the count, order and
   * one page of results. Every control is a link or GET form on the current path, so each view
   * has its own URL, and the regions that depend on it are marked for the filters to swap in
   * place, so a page holds one browser at most.
   *
   * `lead`, such as a chart of every build, sits above the first page of the unfiltered list.
   * With `table`, the visitor may switch the cards for a table captioned with it.
   */
  type Props = {
    url: URL;
    state: BuildsState;
    listing: { items: PublicBuildSummary[]; total: number };
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    /** The listing's last page, given when the requested page is past it. */
    lastPage?: { page: number; href: string } | null;
    /** What an unfiltered empty list says. */
    empty?: string;
    headingLevel?: 2 | 3;
    view?: BuildView;
    table?: string;
    filters?: Snippet;
    lead?: Snippet;
    /** More toolbar actions, before the order. */
    extra?: Snippet;
  };
  let {
    url,
    state,
    listing,
    pagination,
    lastPage = null,
    empty = m.buildsNoMatch(),
    headingLevel = 2,
    view = "cards",
    table,
    filters,
    lead,
    extra,
  }: Props = $props();

  const nav = $derived(
    defineRoute(url.pathname, { ...buildsFields, view: oneOf(["table"]) }).at(url),
  );
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });

  const kinds = $derived(
    [null, ...BUILD_KINDS].map((kind) => ({
      label: kind === null ? m.buildsKindAll() : buildKindLabel(kind),
      href: go({
        ...NO_FILTERS,
        tag: state.tags,
        q: null,
        kind,
        // Another kind may not have this order, nor its search.
        sort: sortName({ kind, q: "", sort: state.sort }),
      }),
      current: kind === state.kind,
    })),
  );
  const sortLabels = {
    relevance: m.buildsSortRelevance,
    newest: m.buildsSortNewest,
    oldest: m.buildsSortOldest,
    updated: m.buildsSortUpdated,
    smallest_volume: m.buildsSortSmallest,
    fastest_open: m.buildsSortFastest,
    fastest_close: m.buildsSortFastestClosing,
    longest_extension: m.buildsSortLongest,
    fastest_extension: m.buildsSortFastestExtension,
    fastest_flight: m.buildsSortFastestFlight,
    smallest_pinhole: m.buildsSortSmallestPinhole,
    fewest_pistons: m.buildsSortFewestPistons,
    title: m.buildsSortTitle,
  } satisfies Record<BuildSort, () => string>;
  const sort = $derived({
    label: m.buildsSort(),
    current: m.buildsSortCurrent({ order: sortLabels[state.sort]() }),
    options: sortsFor(state.kind, state.q).map((value) => ({
      label: sortLabels[value](),
      href: go({ sort: sortName({ ...state, sort: value }) }),
      current: value === state.sort,
    })),
  });
  const views = $derived(
    table === undefined
      ? undefined
      : {
          label: m.creatorView(),
          items: [
            {
              label: m.creatorViewCards(),
              icon: LayoutGrid,
              href: nav.update({ view: null }),
              current: view === "cards",
            },
            {
              label: m.creatorViewTable(),
              icon: Table,
              href: nav.update({ view: "table" }),
              current: view === "table",
            },
          ],
        },
  );

  const filtered = $derived(
    narrows(writeCatalogueFilters(state)) ||
      state.q !== "" ||
      state.edition !== null ||
      state.version !== null,
  );
  const clearFilters = $derived(go({ ...NO_FILTERS, edition: null, version: null, q: null }));
</script>

<Layout pattern="stack" gap="md">
  <div data-swap="builds-kinds"><Tabs label={m.buildsKind()} items={kinds} /></div>
  {@render filters?.()}
  <div data-swap="builds-results" data-list>
    {#if listing.items.length > 0}
      <ResultsToolbar count={m.buildsCount({ count: listing.total })} {sort} view={views} {extra} />
      {#if !filtered && state.kind === null && pagination.prevHref == null}{@render lead?.()}{/if}
      {#if view === "table" && table !== undefined}
        <BuildTable builds={listing.items} caption={table} captionHidden />
      {:else}
        <Layout as="ul" pattern="grid">
          {#each listing.items as build, index (build.id)}
            <BuildCard {build} as="li" {headingLevel} priority={index === 0} />
          {/each}
        </Layout>
      {/if}
      <Pagination
        {...pagination}
        labels={{ nav: m.navPagination(), previous: m.commonPrevious(), next: m.commonNext() }}
      />
    {:else if lastPage !== null}
      <EmptyState
        icon={BookX}
        title={m.buildsPastEnd()}
        description={m.buildsPastEndDetail({ last: lastPage.page })}
      >
        {#snippet actions()}
          <Button variant="primary" href={lastPage.href}
            >{m.buildsLastPage({ last: lastPage.page })}</Button
          >
        {/snippet}
      </EmptyState>
    {:else}
      <EmptyState icon={Blocks} title={filtered || state.kind !== null ? m.buildsNoMatch() : empty}>
        {#snippet actions()}
          {#if filtered}
            <Button href={clearFilters}>{m.buildsClearFilters()}</Button>
          {/if}
        {/snippet}
      </EmptyState>
    {/if}
  </div>
</Layout>
