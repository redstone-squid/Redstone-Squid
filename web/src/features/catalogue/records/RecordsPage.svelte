<script lang="ts">
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import BookX from "@lucide/svelte/icons/book-x";
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { ComponentProps, Snippet } from "svelte";
  import type {
    CatalogueName,
    RecordCriterion,
    RecordListPage,
    SavedFilterDetail,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildKindLabel, recordCriterionLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import type { OverviewSection } from "./overview";
  import { criterionName } from "./presentation";
  import RecordCategoryTable from "./RecordCategoryTable.svelte";
  import RecordOverview from "./RecordOverview.svelte";
  import RecordSeriesCards from "./RecordSeriesCards.svelte";
  import SavedFilters from "@/features/catalogue/filters/SavedFilters.svelte";
  import { recordsFilter } from "@/features/catalogue/filters/saved-filters";
  import { NO_FILTERS } from "@/features/catalogue/filters/catalogue-filters";
  import { listingName, pageName } from "@/features/catalogue/filters/restriction-names";
  import {
    changesRoute,
    CRITERION_COLUMNS,
    hasRecordFilters,
    RECORD_KINDS,
    recordsRoute,
    type RecordsState,
  } from "./records-route";

  /**
   * The records page: who holds each record. Unfiltered, doors open as an `overview` of the ones
   * people look for most. Any filter lists every matching record as cards of one criterion, or
   * as a table with all criteria side by side. The All tab, which only links from elsewhere
   * open, always uses the table. Kind, edition and version, criterion and filters are links or
   * GET forms, so every view has its own URL. The page passes the scope picker as `scope` and
   * the filters as `filters`, so only they hydrate.
   *
   * `listing` holds each series' or category's records together, as `state.view` groups them.
   * `criteria` are those the listing could show, whatever criteria `state` picks. `names` maps
   * restriction slugs to their names, for the heading.
   */
  type Props = {
    url: URL;
    state: RecordsState;
    listing: RecordListPage;
    criteria: RecordCriterion[];
    names?: ReadonlyMap<string, string>;
    /** The opening view's rows, shown in place of `listing`. */
    overview?: OverviewSection[] | null;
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
    names,
    overview = null,
    pagination,
    lastPage = null,
    saved,
    scope,
    filters,
  }: Props = $props();

  const nav = $derived(recordsRoute(state.edition).at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });

  // Door sizes, types and restrictions mostly mean nothing to the other kinds.
  const kinds = $derived(
    RECORD_KINDS.filter((kind) => kind !== "all" || state.kind === "all").map((kind) => ({
      label: kind === "all" ? m.recordsKindAll() : buildKindLabel(kind),
      href: go({
        kind: kind === "door" ? null : kind,
        opening: null,
        door_type: null,
        restriction: null,
        restriction_match: null,
      }),
      current: kind === state.kind,
    })),
  );

  const table = $derived(state.view === "grid");
  const shown = $derived(table ? undefined : state.criteria[0]);
  const offered = $derived(
    CRITERION_COLUMNS.filter((criterion) => criteria.includes(criterion) || criterion === shown),
  );
  // Compound criteria wait behind "More", each saying what it compares.
  const compound = {
    fastest_smallest: m.recordsCriterionFastestSmallestHint,
    smallest_fastest: m.recordsCriterionSmallestFastestHint,
    frontier: m.recordsCriterionFrontierHint,
  } as const;
  const isCompound = (criterion: RecordCriterion): criterion is keyof typeof compound =>
    criterion in compound;
  const choice = (criterion: RecordCriterion) => ({
    href: go({ criterion: criterion === "smallest" ? null : [criterion], view: null }),
    current: criterion === shown,
  });
  const moreMenu = $derived({
    trigger: {
      variant: "segment" as const,
      label: table
        ? m.recordsCompare()
        : shown !== undefined && isCompound(shown)
          ? criterionName(shown)
          : m.recordsCriterionMore(),
      current: table || (shown !== undefined && isCompound(shown)),
    },
    items: [
      ...offered.filter(isCompound).map((criterion) => ({
        ...choice(criterion),
        label: criterionName(criterion),
        description: compound[criterion](),
      })),
      { kind: "separator" as const },
      {
        label: m.recordsCompare(),
        description: m.recordsCompareHint(),
        href: go({ criterion: null, view: "grid" }),
        current: table,
      },
    ],
  });

  const heading = $derived.by(() => {
    const what = listingName(state.kind, state, names);
    if (shown === undefined) return m.recordsHeadingCompare({ what });
    if (shown === "fastest_smallest") return m.recordsHeadingFastestSmallest({ what });
    if (shown === "smallest_fastest") return m.recordsHeadingSmallestFastest({ what });
    if (shown === "frontier") return m.recordsHeadingFrontier({ what });
    return m.recordsHeading({ criterion: recordCriterionLabel(shown), what });
  });
  const reworded = (name: CatalogueName) => pageName(name, state);
  const cleared = $derived(go({ ...NO_FILTERS, q: null, view: null }));
</script>

<!-- data-swap marks what depends on the address, so the filters can update it in place. -->
<Layout pattern="stack" gap="lg">
  <div data-swap="records-header">
    <PageHeader title={m.recordsTitle()}>
      {#snippet actions()}
        <Link
          href={changesRoute(state.edition).href({
            query: {
              kind: state.kind === "door" ? null : state.kind,
              scope: state.scope === "all_time" ? null : state.scope,
            },
          })}
          variant="standalone">{m.recordsRecentChangesLink()}</Link
        >
        {#if saved}<SavedFilters current={recordsFilter(state)} {saved} />{/if}
        {@render scope?.()}
      {/snippet}
    </PageHeader>
  </div>
  <Layout pattern="stack" gap="md">
    <div data-swap="records-scope">
      <Layout pattern="stack" gap="md">
        <Tabs label={m.recordBuildKind()} items={kinds} />
        {#if state.kind !== "all" && offered.length > 1}
          <SegmentedControl
            label={m.recordsCriterion()}
            size="md"
            items={offered
              .filter((criterion) => !isCompound(criterion))
              .map((criterion) => ({
                ...choice(criterion),
                label: recordCriterionLabel(criterion),
              }))}
          >
            {#snippet more()}
              <Menu nojs align="start" label={m.recordsCriterionMore()} {...moreMenu} />
            {/snippet}
          </SegmentedControl>
        {/if}
      </Layout>
    </div>
    {@render filters?.()}
    <div data-swap="records-results" data-list>
      {#if overview !== null}
        <RecordOverview {url} {state} rows={overview} />
      {:else if listing.items.length > 0}
        <Section title={heading} description={m.recordsCount({ count: listing.total })}>
          {#snippet actions()}
            {#if state.kind === "door" && (table || state.q !== "" || hasRecordFilters(state))}
              <div data-in-place>
                <Button href={cleared} icon={ArrowLeft} size="sm" variant="quiet"
                  >{m.recordsBackToOverview()}</Button
                >
              </div>
            {/if}
          {/snippet}
          {#if table}
            <RecordCategoryTable
              records={listing.items}
              recordScope={state}
              criteria={offered.filter(
                (criterion) => state.criteria.length === 0 || state.criteria.includes(criterion),
              )}
              caption={heading}
              names={reworded}
            />
          {:else}
            <RecordSeriesCards records={listing.items} recordScope={state} names={reworded} />
          {/if}
        </Section>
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
            {#if state.q !== ""}
              <Button href={go({ q: null })}>{m.navClearSearch()}</Button>
            {/if}
            {#if hasRecordFilters(state)}
              <Button href={go(NO_FILTERS)}>{m.recordsClearFilters()}</Button>
            {/if}
          {/snippet}
        </EmptyState>
      {/if}
    </div>
  </Layout>
</Layout>
