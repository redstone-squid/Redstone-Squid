<script lang="ts">
  import BookX from "@lucide/svelte/icons/book-x";
  import ListFilter from "@lucide/svelte/icons/list-filter";
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { ComponentProps, Snippet } from "svelte";
  import type {
    RecordCategoryPage,
    RecordCategorySort,
    RecordCriterion,
    RecordSeriesPage,
    RecordVersionOption,
  } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import { localizePath } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import {
    buildKindLabel,
    recordCriterionLabel,
    versionScopeLabel,
  } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Chip from "@/ui/feedback/Chip.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import RecordCategoryTable from "./RecordCategoryTable.svelte";
  import RecordSeriesList from "./RecordSeriesList.svelte";
  import { editionLabel } from "./presentation";
  import { ANY_DOOR_SIZE, isAnyDoorSize } from "./door-size";
  import {
    BUILD_KINDS,
    CRITERION_COLUMNS,
    EDITIONS,
    editionPath,
    RECORD_VIEWS,
    recordsRoute,
    type RecordsState,
    type RecordsView,
  } from "./records-route";

  /**
   * The records page: who holds each record, as series of one criterion's records by size, or
   * as a grid of categories with any criteria side by side. Kind tabs, the version scope, view,
   * filters, criteria and sort are links or GET forms, so every view has its own URL. The page
   * passes the size and tag filters as `filters`, so only they hydrate.
   *
   * `listing.view` must match `state.view`; it says which listing the page loaded.
   */
  type Props = {
    url: URL;
    state: RecordsState;
    listing: (RecordSeriesPage & { view: "series" }) | (RecordCategoryPage & { view: "grid" });
    versionOptions?: RecordVersionOption[];
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    /** The listing's last page, given when the requested page is past it. */
    lastPage?: { page: number; href: string } | null;
    filters?: Snippet;
  };
  let {
    url,
    state,
    listing,
    pagination,
    versionOptions = [],
    lastPage = null,
    filters,
  }: Props = $props();

  const nav = $derived(recordsRoute(state.edition).at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });

  // Each edition has its own releases, so switching keeps the filters but starts from all time.
  const editionQuery = $derived(
    new URLSearchParams(
      [...url.searchParams].filter(([key]) => key !== "scope" && key !== "page"),
    ).toString(),
  );
  const editions = $derived(
    EDITIONS.map((edition) => ({
      label: editionLabel(edition),
      href: localizePath(
        editionQuery === "" ? editionPath(edition) : `${editionPath(edition)}?${editionQuery}`,
      ),
      current: edition === state.edition,
    })),
  );
  const kinds = $derived(
    BUILD_KINDS.map((kind) => ({
      label: buildKindLabel(kind),
      href: go({ kind: kind === "door" ? null : kind, ...ANY_DOOR_SIZE }),
      current: kind === state.kind,
      count: m.recordsCount({ count: listing.choices.kinds[kind] ?? 0 }),
    })),
  );
  // All-time leads, then the API's aliases and releases. An alias names its release below it.
  const versions = $derived([
    {
      label: versionScopeLabel("all_time"),
      href: go({ scope: null }),
      current: state.scope === "all_time",
    },
    ...versionOptions.map(({ key, version_id, release }) => {
      const fixed = key === String(version_id);
      return {
        label: fixed ? release : key === "up_to_date" ? versionScopeLabel(key) : key,
        description: fixed ? undefined : release,
        href: go({ scope: key }),
        current: state.scope === key,
      };
    }),
  ]);
  const sortLabels = {
    catalogue: m.recordsSortCatalogue,
    recently_changed: m.recordsSortRecent,
  } satisfies Record<RecordCategorySort, () => string>;
  const sort = $derived({
    label: m.recordsSort(),
    current: m.recordsSortCurrent({ order: sortLabels[state.sort]() }),
    options: (["catalogue", "recently_changed"] satisfies RecordCategorySort[]).map((value) => ({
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
      (criterion) => criterion in listing.choices.criteria || state.criteria.includes(criterion),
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
      description: m.recordsCategoryCount({ count: listing.choices.criteria[criterion] ?? 0 }),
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
        description: m.recordsCategoryCount({ count: listing.choices.criteria[criterion] ?? 0 }),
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
  // Chosen tags by name; a tag no listed category carries keeps its slug.
  const tagNames = $derived(new Map(listing.choices.tags.map((tag) => [tag.slug, tag.name])));
  const filtered = $derived(
    !isAnyDoorSize(state.size) ||
      state.tags.length > 0 ||
      (state.view === "grid" && state.criteria.length > 0),
  );
  const menu = $derived(state.view === "series" ? criterionMenu : criteriaMenu);
</script>

<Layout pattern="stack" gap="lg">
  <PageHeader title={m.recordsTitle()}>
    {#snippet actions()}
      <SegmentedControl label={m.recordsEdition()} size="sm" items={editions} />
    {/snippet}
  </PageHeader>
  <Layout pattern="stack" gap="md">
    <Layout pattern="cluster" gap="sm" justify="between" align="center">
      <Tabs label={m.recordBuildKind()} items={kinds} />
      {#if versions.length > 1}
        <Menu
          nojs
          label={m.recordVersionScope()}
          trigger={{
            label: versions.find(({ current }) => current)?.label ?? state.scope,
            size: "sm",
          }}
          items={versions}
        />
      {/if}
    </Layout>
    {@render filters?.()}
    {#if state.tags.length > 0}
      <Layout pattern="cluster" gap="xs">
        {#each state.tags as tag (tag)}
          <Chip
            removeLabel={m.recordsRemoveTag({ tag: tagNames.get(tag) ?? tag })}
            removeHref={go({ tag: state.tags.filter((other) => other !== tag) })}
            >{tagNames.get(tag) ?? tag}</Chip
          >
        {/each}
      </Layout>
    {/if}
    {#if listing.items.length > 0}
      <ResultsToolbar
        count={listing.view === "series"
          ? m.recordsSeriesCount({ count: listing.total })
          : m.recordsCategoryCount({ count: listing.total })}
        {sort}
      >
        {#snippet extra()}
          <SegmentedControl label={m.recordsView()} size="sm" items={views} />
          {#if offered.length > 1}
            <Menu
              nojs
              label={menu.label}
              trigger={{ label: menu.current, icon: ListFilter, size: "sm" }}
              items={menu.items}
            />
          {/if}
        {/snippet}
      </ResultsToolbar>
      {#if listing.view === "series"}
        <RecordSeriesList series={listing.items} />
      {:else}
        <RecordCategoryTable
          categories={listing.items}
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
          {#if filtered}
            <Button href={go({ ...ANY_DOOR_SIZE, tag: null, criterion: null })}
              >{m.recordsClearFilters()}</Button
            >
          {/if}
        {/snippet}
      </EmptyState>
    {/if}
  </Layout>
</Layout>
