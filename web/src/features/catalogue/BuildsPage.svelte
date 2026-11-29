<script lang="ts">
  import BookX from "@lucide/svelte/icons/book-x";
  import Blocks from "@lucide/svelte/icons/blocks";
  import ListFilter from "@lucide/svelte/icons/list-filter";
  import Search from "@lucide/svelte/icons/search";
  import type { ComponentProps } from "svelte";
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import ActiveFilters from "@/ui/patterns/ActiveFilters.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import BuildCard from "./BuildCard.svelte";
  import BuildFilters from "./BuildFilters.svelte";
  import {
    BUILD_SORTS,
    buildsRoute,
    buildsSearchQuery,
    type BuildSort,
    type BuildsState,
  } from "./builds-route";
  import { ANY_DOOR_SIZE, doorSizeLabel, isAnyDoorSize } from "./door-size";
  import { categoryLabel } from "./presentation";
  import { BUILD_KINDS } from "./records-route";
  import { searchRoute } from "./search-route";

  /**
   * The builds page: every build, narrowed by kind tabs and filters, as cards. Like the
   * records page, every control is a link or GET form, so each view has its own URL. The
   * filters are too many for a row above the results, so they sit beside them, behind a
   * button on phones.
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
  };
  let { url, state, listing, tagNames, pagination, lastPage = null }: Props = $props();

  const nav = $derived(buildsRoute.at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });

  const kinds = $derived(
    [null, ...BUILD_KINDS].map((kind) => ({
      label: kind === null ? m.buildsKindAll() : buildKindLabel(kind),
      href: go({ kind, ...ANY_DOOR_SIZE }),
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

  const tagName = (tag: string) => tagNames[tag] ?? tag;
  const chips = $derived([
    ...(isAnyDoorSize(state.size)
      ? []
      : [{ label: doorSizeLabel(state.size), clear: go(ANY_DOOR_SIZE) }]),
    ...state.tags.map((tag) => ({
      label: tagName(tag),
      clear: go({ tag: state.tags.filter((other) => other !== tag) }),
    })),
  ]);
  const clearFilters = $derived(go({ ...ANY_DOOR_SIZE, tag: null }));
  const query = $derived(buildsSearchQuery(state, tagNames));
</script>

<Layout pattern="stack" gap="lg">
  <PageHeader title={m.buildsTitle()} />
  <Layout pattern="stack" gap="md">
    <Tabs label={m.buildsKind()} items={kinds} />
    <SplitLayout
      sidebarLabel={m.buildsFilters()}
      collapse="sheet"
      trigger={{ label: m.buildsFilters(), icon: ListFilter }}
      closeLabel={m.buildsFiltersClose()}
    >
      {#snippet sidebar()}
        <BuildFilters {url} {state} />
      {/snippet}
      <Layout pattern="stack" gap="md">
        <ActiveFilters
          items={chips.map((chip) => ({
            label: chip.label,
            removeLabel: m.buildsRemoveFilter({ filter: chip.label }),
            removeHref: chip.clear,
          }))}
          clearHref={clearFilters}
          labels={{ region: m.buildsActiveFilters(), clear: m.buildsClearFilters() }}
        />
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
              <BuildCard
                {build}
                category={categoryLabel(build.category)}
                as="li"
                headingLevel={2}
                priority={index === 0}
              />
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
              {#if chips.length > 0}
                <Button href={clearFilters}>{m.buildsClearFilters()}</Button>
              {/if}
            {/snippet}
          </EmptyState>
        {/if}
      </Layout>
    </SplitLayout>
  </Layout>
</Layout>
