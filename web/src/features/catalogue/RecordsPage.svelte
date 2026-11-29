<script lang="ts">
  import BookX from "@lucide/svelte/icons/book-x";
  import ListFilter from "@lucide/svelte/icons/list-filter";
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { ComponentProps, Snippet } from "svelte";
  import type {
    RecordCategoryPage,
    RecordCategorySort,
    RecordCriterion,
    RecordHolderChange,
    VersionScope,
  } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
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
  import RecentHolderChanges from "./RecentHolderChanges.svelte";
  import RecordCategoryTable from "./RecordCategoryTable.svelte";
  import { ANY_DOOR_SIZE, isAnyDoorSize } from "./door-size";
  import { BUILD_KINDS, CRITERION_COLUMNS, recordsRoute, type RecordsState } from "./records-route";

  /**
   * The records page: who holds each record, one row per category. Kind tabs, the version
   * scope, filters, criteria and sort are links or GET forms, so every view has its own URL.
   * The page passes the size and tag filters as `filters`, so only they hydrate.
   *
   * Criteria narrow what is listed rather than hiding table columns, so any later view of the
   * results honours them too.
   */
  type Props = {
    url: URL;
    state: RecordsState;
    listing: RecordCategoryPage;
    /** Recent holder changes in the same view; empty after the first page. */
    changes: RecordHolderChange[];
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    /** The listing's last page, given when the requested page is past it. */
    lastPage?: { page: number; href: string } | null;
    filters?: Snippet;
  };
  let { url, state, listing, changes, pagination, lastPage = null, filters }: Props = $props();

  const nav = $derived(recordsRoute.at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });

  const kinds = $derived(
    BUILD_KINDS.map((kind) => ({
      label: buildKindLabel(kind),
      href: go({ kind: kind === "door" ? null : kind, ...ANY_DOOR_SIZE }),
      current: kind === state.kind,
      count: m.recordsCount({ count: listing.choices.kinds[kind] ?? 0 }),
    })),
  );
  const scopes = $derived(
    (["all_time", "up_to_date"] satisfies VersionScope[]).map((scope) => ({
      label: versionScopeLabel(scope),
      href: go({ scope: scope === "all_time" ? null : scope }),
      current: scope === state.scope,
    })),
  );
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
  // Picking a criterion adds it to the chosen ones; picking a chosen one drops it.
  const toggled = (criterion: RecordCriterion) =>
    state.criteria.includes(criterion)
      ? state.criteria.filter((other) => other !== criterion)
      : CRITERION_COLUMNS.filter((other) => other === criterion || state.criteria.includes(other));
  const offered = $derived(
    CRITERION_COLUMNS.filter(
      (criterion) => criterion in listing.choices.criteria || state.criteria.includes(criterion),
    ),
  );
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
    !isAnyDoorSize(state.size) || state.tags.length > 0 || state.criteria.length > 0,
  );
</script>

<Layout pattern="stack" gap="lg">
  <PageHeader title={m.recordsTitle()} />
  <Layout pattern="stack" gap="md">
    <Layout pattern="cluster" gap="sm" justify="between" align="center">
      <Tabs label={m.recordBuildKind()} items={kinds} />
      <SegmentedControl label={m.recordVersionScope()} items={scopes} />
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
    {#if changes.length > 0}
      <RecentHolderChanges {changes} />
    {/if}
    {#if listing.items.length > 0}
      <ResultsToolbar count={m.recordsCategoryCount({ count: listing.total })} {sort}>
        {#snippet extra()}
          {#if offered.length > 1}
            <Menu
              nojs
              label={criteriaMenu.label}
              trigger={{ label: criteriaMenu.current, icon: ListFilter, size: "sm" }}
              items={criteriaMenu.items}
            />
          {/if}
        {/snippet}
      </ResultsToolbar>
      <RecordCategoryTable
        categories={listing.items}
        criteria={columns}
        caption={m.recordsTitle()}
      />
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
