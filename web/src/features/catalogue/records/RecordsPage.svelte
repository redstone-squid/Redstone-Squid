<script lang="ts">
  import BookX from "@lucide/svelte/icons/book-x";
  import ListFilter from "@lucide/svelte/icons/list-filter";
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { ComponentProps, Snippet } from "svelte";
  import type { RecordCriterion, RecordListPage, SavedFilterDetail } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { buildKindLabel, recordCriterionLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import RecordCategoryTable from "./RecordCategoryTable.svelte";
  import RecordSeriesCards from "./RecordSeriesCards.svelte";
  import SavedFilters from "@/features/catalogue/filters/SavedFilters.svelte";
  import { recordsFilter } from "@/features/catalogue/filters/saved-filters";
  import { hasFilters, NO_FILTERS } from "@/features/catalogue/filters/catalogue-filters";
  import {
    RECORD_KINDS,
    RECORD_SORTS,
    CRITERION_COLUMNS,
    RECORD_VIEWS,
    recordsRoute,
    type RecordsSort,
    type RecordsState,
    type RecordsView,
  } from "./records-route";

  /**
   * The records page: who holds each record, as series of one criterion's records by size, or
   * as a grid of categories with any criteria side by side. The All tab lists every kind in the
   * grid, where a kind's rows leave the criteria it lacks empty. Kind tabs, the edition and version
   * scope, view, filters, criteria and sort are links or GET forms, so every view has its own
   * URL. The page passes the scope picker as `scope` and the filters as `filters`, so only they
   * hydrate.
   *
   * `listing` holds each series' or category's records together, as `state.view` groups them.
   * `criteria` are those the listing could show, whatever criteria `state` picks, so the grid's
   * columns don't shift between pages.
   */
  type Props = {
    url: URL;
    state: RecordsState;
    listing: RecordListPage;
    criteria: RecordCriterion[];
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    /** The listing's last page, given when the requested page is past it. */
    lastPage?: { page: number; href: string } | null;
    /** The visitor's saved filters; null or omitted when signed out. */
    saved?: SavedFilterDetail[] | null;
    scope?: Snippet;
    filters?: Snippet;
    /** Never rendered. Astro's type check passes two or more named slots as `children`. */
    children?: Snippet;
  };
  // eslint-disable-next-line svelte/no-unused-props -- `children` exists only for Astro's type check.
  let {
    url,
    state,
    listing,
    criteria,
    pagination,
    lastPage = null,
    saved,
    scope,
    filters,
  }: Props = $props();

  const nav = $derived(recordsRoute(state.edition).at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });

  const kinds = $derived(
    RECORD_KINDS.map((kind) => ({
      label: kind === "all" ? m.recordsKindAll() : buildKindLabel(kind),
      href: go({ kind: kind === "door" ? null : kind, opening: null, door_type: null }),
      current: kind === state.kind,
    })),
  );
  const sortLabels = {
    catalogue: m.recordsSortCatalogue,
    recently_changed: m.recordsSortRecent,
  } satisfies Record<RecordsSort, () => string>;
  const sort = $derived({
    label: m.recordsSort(),
    current: m.recordsSortCurrent({ order: sortLabels[state.sort]() }),
    options: RECORD_SORTS.map((value) => ({
      label: sortLabels[value](),
      href: go({ sort: value === "catalogue" ? null : value }),
      current: value === state.sort,
    })),
  });
  const viewLabels = {
    series: m.recordsViewSeries,
    grid: m.recordsViewGrid,
  } satisfies Record<RecordsView, () => string>;
  // The criteria carry over, so a series of one criterion opens as the grid's only column.
  const views = $derived(
    RECORD_VIEWS.map((view) => ({
      label: viewLabels[view](),
      href: go({ view: view === "series" ? null : view }),
      current: view === state.view,
    })),
  );
  // In the grid, picking a criterion adds it to the chosen ones; picking a chosen one drops it.
  const toggled = (criterion: RecordCriterion) =>
    state.criteria.includes(criterion)
      ? state.criteria.filter((other) => other !== criterion)
      : CRITERION_COLUMNS.filter((other) => other === criterion || state.criteria.includes(other));
  const offered = $derived(
    CRITERION_COLUMNS.filter(
      (criterion) => criteria.includes(criterion) || state.criteria.includes(criterion),
    ),
  );
  // A series compares one criterion, so picking one replaces the other.
  const criterionMenu = $derived({
    label: m.recordsCriterion(),
    current: m.recordsCriterionCurrent({
      criterion: recordCriterionLabel(state.criteria[0] ?? "smallest"),
    }),
    items: offered.map((criterion) => ({
      label: recordCriterionLabel(criterion),
      href: go({ criterion: criterion === "smallest" ? null : [criterion] }),
      current: state.criteria.includes(criterion),
    })),
  });
  const criteriaMenu = $derived({
    label: m.recordsCriteria(),
    current: m.recordsCriteriaCurrent({
      criteria:
        state.criteria.length === 0
          ? m.recordsCriteriaAll()
          : state.criteria.length > 2
            ? m.recordsCriteriaSome({ count: state.criteria.length })
            : formatList(state.criteria.map((criterion) => recordCriterionLabel(criterion))),
    }),
    items: [
      {
        label: m.recordsCriteriaAll(),
        href: go({ criterion: null }),
        current: state.criteria.length === 0,
      },
      { kind: "separator" as const },
      ...offered.map((criterion) => ({
        label: recordCriterionLabel(criterion),
        href: go({ criterion: toggled(criterion) }),
        current: state.criteria.includes(criterion),
      })),
    ],
  });
  const columns = $derived(
    offered.filter(
      (criterion) => state.criteria.length === 0 || state.criteria.includes(criterion),
    ),
  );
  const filtered = $derived(
    hasFilters(state) || (state.view === "grid" && state.criteria.length > 0),
  );
  const menu = $derived(state.view === "series" ? criterionMenu : criteriaMenu);
</script>

<!-- data-swap marks what depends on the address, so the filters can update it in place. -->
<Layout pattern="stack" gap="lg">
  <div data-swap="records-header">
    <PageHeader title={m.recordsTitle()}>
      {#snippet actions()}
        {#if saved}<SavedFilters current={recordsFilter(state, url)} {saved} />{/if}
        {@render scope?.()}
      {/snippet}
    </PageHeader>
  </div>
  <Layout pattern="stack" gap="md">
    <div data-swap="records-scope">
      <Tabs label={m.recordBuildKind()} items={kinds} />
    </div>
    {@render filters?.()}
    <div data-swap="records-results" data-list>
      {#if listing.items.length > 0}
        <ResultsToolbar count={m.recordsCount({ count: listing.total })} {sort}>
          {#snippet extra()}
            {#if state.kind !== "all"}
              <SegmentedControl label={m.recordsView()} size="sm" items={views} />
            {/if}
            {#if offered.length > 1}
              <Menu
                nojs
                label={menu.label}
                trigger={{ label: menu.current, icon: ListFilter, variant: "text" }}
                items={menu.items}
              />
            {/if}
          {/snippet}
        </ResultsToolbar>
        {#if state.view === "series"}
          <RecordSeriesCards records={listing.items} recordScope={state} />
        {:else}
          <RecordCategoryTable
            records={listing.items}
            recordScope={state}
            criteria={columns}
            caption={m.recordsTitle()}
          />
        {/if}
        <Pagination
          {...pagination}
          labels={{ nav: m.navPagination(), previous: m.commonPrevious(), next: m.commonNext() }}
        />
      {:else if lastPage !== null}
        <EmptyState
          icon={BookX}
          title={m.recordsPastEnd()}
          description={m.recordsPastEndDetail({ last: lastPage.page })}
        >
          {#snippet actions()}
            <Button variant="primary" href={lastPage.href}
              >{m.recordsLastPage({ last: lastPage.page })}</Button
            >
          {/snippet}
        </EmptyState>
      {:else}
        <EmptyState icon={Trophy} title={m.recordsNoMatch()}>
          {#snippet actions()}
            {#if url.searchParams.has("q")}
              <Button href={go({ q: null })}>{m.navClearSearch()}</Button>
            {/if}
            {#if filtered || (url.searchParams.has("q") && state.view === "series")}
              <Button
                href={go({
                  ...NO_FILTERS,
                  criterion: null,
                  view: url.searchParams.has("q") ? "grid" : undefined,
                })}>{m.recordsClearFilters()}</Button
              >
            {/if}
          {/snippet}
        </EmptyState>
      {/if}
    </div>
  </Layout>
</Layout>
