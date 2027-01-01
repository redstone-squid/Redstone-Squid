<script lang="ts">
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import BookX from "@lucide/svelte/icons/book-x";
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { ComponentProps, Snippet } from "svelte";
  import type {
    CatalogueName,
    OpeningRecords,
    RecordCriterion,
    RecordListPage,
    SavedFilterDetail,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import List from "@/ui/data/List.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import type { OverviewSection } from "./overview";
  import OpeningRecordRow from "./OpeningRecordRow.svelte";
  import { criterionName, noHolderText } from "./presentation";
  import RecordCategoryTable from "./RecordCategoryTable.svelte";
  import RecordOverview from "./RecordOverview.svelte";
  import RecordSeriesCards from "./RecordSeriesCards.svelte";
  import OtherCatalogues from "@/features/catalogue/OtherCatalogues.svelte";
  import SavedFilters from "@/features/catalogue/filters/SavedFilters.svelte";
  import { recordsFilter } from "@/features/catalogue/filters/saved-filters";
  import {
    boundsFor,
    KIND_MEASUREMENTS,
    NO_FILTERS,
  } from "@/features/catalogue/filters/catalogue-filters";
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
   * the filters, with the criterion picker, as `filters`, so only they hydrate.
   *
   * `listing` holds each series' or category's records together, as `state.view` groups them.
   * `criteria` are those the listing could show, whatever criteria `state` picks. `names` maps
   * restriction slugs to their names, for the heading. `openings` holds the records nobody has
   * saved at the one opening listed, shown after the saved ones.
   */
  type Props = {
    url: URL;
    state: RecordsState;
    listing: RecordListPage;
    openings?: OpeningRecords | null;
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
    openings = null,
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

  // A kind's own filters and its restrictions mostly mean nothing to the others.
  const ownFilters = Object.fromEntries(boundsFor(KIND_MEASUREMENTS).map((bound) => [bound, null]));
  const kinds = $derived(
    RECORD_KINDS.filter((kind) => kind !== "all" || state.kind === "all").map((kind) => ({
      label: kind === "all" ? m.recordsKindAll() : buildKindLabel(kind),
      href: go({
        kind: kind === "door" ? null : kind,
        opening: null,
        door_type: null,
        direction: null,
        flight: null,
        ...ownFilters,
        restriction: null,
        restriction_match: null,
      }),
      current: kind === state.kind,
    })),
  );

  const table = $derived(state.view === "table");
  const shown = $derived(table ? undefined : state.criteria[0]);
  const columns = $derived(
    CRITERION_COLUMNS.filter(
      (criterion) =>
        criteria.includes(criterion) &&
        (state.criteria.length === 0 || state.criteria.includes(criterion)),
    ),
  );

  const heading = $derived.by(() => {
    const what = listingName(state.kind, state, names);
    if (shown === undefined) return m.recordsHeadingCompare({ what });
    return m.recordsHeading({ criterion: criterionName(shown), what });
  });
  const reworded = (name: CatalogueName) => pageName(name, state);
  const calculated = $derived(openings?.items ?? []);
  const cleared = $derived(go({ ...NO_FILTERS, q: null, view: null, sort: null }));
  const sortLabels = {
    catalogue: m.recordsSortCatalogue,
    changed: m.recordsSortChanged,
  } satisfies Record<RecordsState["sort"], () => string>;
  const sort = $derived({
    label: m.buildsSort(),
    current: m.buildsSortCurrent({ order: sortLabels[state.sort]() }),
    options: (["catalogue", "changed"] as const).map((value) => ({
      label: sortLabels[value](),
      href: go({ sort: value === "catalogue" ? null : value }),
      current: value === state.sort,
    })),
  });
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
              version: state.scope === "all_time" ? null : state.scope,
            },
          })}
          variant="standalone">{m.recordsRecentChangesLink()}</Link
        >
        {#if saved}<SavedFilters current={recordsFilter(state)} {saved} />{/if}
        {@render scope?.()}
      {/snippet}
    </PageHeader>
  </div>
  <Layout pattern="stack" gap="lg">
    <Layout pattern="stack" gap="md">
      <div data-swap="records-scope">
        <Tabs label={m.recordBuildKind()} items={kinds} />
      </div>
      {@render filters?.()}
    </Layout>
    <div data-swap="records-results" data-list>
      {#if overview !== null}
        <RecordOverview {url} {state} rows={overview} />
      {:else if listing.items.length > 0}
        <Section title={heading} description={m.recordsCount({ count: listing.total })}>
          {#snippet actions()}
            <ResultsToolbar {sort}>
              {#snippet extra()}
                {#if state.kind === "door" && (table || state.q !== "" || state.sort !== "catalogue" || hasRecordFilters(state))}
                  <Button href={cleared} icon={ArrowLeft} size="sm" variant="quiet"
                    >{m.recordsBackToOverview()}</Button
                  >
                {/if}
              {/snippet}
            </ResultsToolbar>
          {/snippet}
          {#if table}
            <RecordCategoryTable
              records={listing.items}
              recordScope={state}
              criteria={columns}
              caption={heading}
              names={reworded}
            />
          {:else}
            <RecordSeriesCards
              records={listing.items}
              spans={listing.multi_size_records}
              recordScope={state}
              names={reworded}
            />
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
      {:else if calculated.length === 0}
        <EmptyState
          icon={Trophy}
          title={openings?.no_holder == null
            ? m.recordsNoMatch()
            : noHolderText(openings.no_holder)}
        >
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
      {#if calculated.length > 0}
        <Section
          title={listing.items.length > 0 ? m.recordsOpeningsMore() : heading}
          description={m.recordCalculated()}
        >
          <List>
            {#each calculated as record (record.catalogue_name.inline)}
              <OpeningRecordRow {record} title={record.catalogue_name.inline} recordScope={state} />
            {/each}
          </List>
        </Section>
      {/if}
    </div>
  </Layout>
  <OtherCatalogues />
</Layout>
