<script lang="ts">
  import BookX from "@lucide/svelte/icons/book-x";
  import Blocks from "@lucide/svelte/icons/blocks";
  import Search from "@lucide/svelte/icons/search";
  import type { ComponentProps, Snippet } from "svelte";
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import BuildCard from "./BuildCard.svelte";
  import {
    BUILD_SORTS,
    buildsRoute,
    buildsSearchQuery,
    type BuildSort,
    type BuildsState,
  } from "./builds-route";
  import { BUILD_KINDS, hasFilters, NO_FILTERS } from "./records-route";
  import { searchRoute } from "./search-route";

  /**
   * The builds page: every build, narrowed by kind tabs and filters, as cards. Like the
   * records page, every control is a link or GET form, so each view has its own URL. The page
   * passes `BuildFilters` as `filters` and `BuildScopePicker` as `scope`, so only they hydrate.
   */
  type Props = {
    url: URL;
    state: BuildsState;
    listing: { items: PublicBuildSummary[]; total: number };
    /** Names of the chosen tags by slug; a tag missing here shows its slug. */
    tagNames: Record<string, string>;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    /** The listing's last page, given when the requested page is past it. */
    lastPage?: { page: number; href: string } | null;
    /** The edition and version picker, beside the title. */
    scope?: Snippet;
    filters?: Snippet;
    /** Astro's slot typing includes the two named island children. */
    children?: Snippet;
  };
  // eslint-disable-next-line svelte/no-unused-props -- `children` exists only for Astro's type check.
  let {
    url,
    state,
    listing,
    tagNames,
    pagination,
    lastPage = null,
    scope,
    filters,
  }: Props = $props();

  const nav = $derived(buildsRoute.at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });

  const kinds = $derived(
    [null, ...BUILD_KINDS].map((kind) => ({
      label: kind === null ? m.buildsKindAll() : buildKindLabel(kind),
      href: go({ ...NO_FILTERS, tag: state.tags, q: null, kind }),
      current: kind === state.kind,
    })),
  );
  const sortLabels = {
    newest: m.buildsSortNewest,
    fastest_open: m.buildsSortFastest,
    smallest_volume: m.buildsSortSmallest,
    updated: m.buildsSortUpdated,
  } satisfies Record<BuildSort, () => string>;
  const sort = $derived({
    label: m.buildsSort(),
    current: m.buildsSortCurrent({ order: sortLabels[state.sort]() }),
    options: BUILD_SORTS.map((value) => ({
      label: sortLabels[value](),
      href: go({ sort: value === "newest" ? null : value }),
      current: value === state.sort,
    })),
  });

  const filtered = $derived(
    hasFilters(state) ||
      state.q !== "" ||
      state.edition !== undefined ||
      state.version !== undefined,
  );
  const clearFilters = $derived(go({ ...NO_FILTERS, edition: null, version: null, q: null }));
  const query = $derived(buildsSearchQuery(state, tagNames));
</script>

<!-- data-swap marks what depends on the address, so the filters can update it in place. -->
<Layout pattern="stack" gap="lg">
  <div data-swap="builds-header">
    <PageHeader title={m.buildsTitle()}>
      {#snippet actions()}
        {@render scope?.()}
      {/snippet}
    </PageHeader>
  </div>
  <Layout pattern="stack" gap="md">
    <div data-swap="builds-kinds"><Tabs label={m.buildsKind()} items={kinds} /></div>
    {@render filters?.()}
    <div data-swap="builds-results">
      {#if listing.items.length > 0}
        <ResultsToolbar count={m.buildsCount({ count: listing.total })} {sort}>
          {#snippet extra()}
            {#if query !== null}
              <Button
                size="sm"
                variant="quiet"
                icon={Search}
                href={nav.link(searchRoute, { query: { q: query, scope: "builds" } })}
                >{m.buildsSearchThese()}</Button
              >
            {/if}
          {/snippet}
        </ResultsToolbar>
        <Layout as="ul" pattern="grid">
          {#each listing.items as build, index (build.id)}
            <BuildCard {build} as="li" headingLevel={2} priority={index === 0} />
          {/each}
        </Layout>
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
        <EmptyState icon={Blocks} title={m.buildsNoMatch()}>
          {#snippet actions()}
            {#if filtered}
              <Button href={clearFilters}>{m.buildsClearFilters()}</Button>
            {/if}
          {/snippet}
        </EmptyState>
      {/if}
    </div>
  </Layout>
</Layout>
