<script lang="ts">
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { Snippet } from "svelte";
  import type {
    RecordCategoryPage,
    RecordCategorySort,
    RecordHolderChange,
    VersionScope,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildKindLabel, versionScopeLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Chip from "@/ui/feedback/Chip.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import RecentHolderChanges from "./RecentHolderChanges.svelte";
  import RecordCategoryTable from "./RecordCategoryTable.svelte";
  import { ANY_DOOR_SIZE, isAnyDoorSize } from "./door-size";
  import { BUILD_KINDS, CRITERION_COLUMNS, recordsRoute, type RecordsState } from "./records-route";

  /**
   * The records page: who holds each record, one row per category. Kind tabs, the version
   * scope, filters and sort are links or GET forms, so every view has its own URL. The page
   * passes the size and tag filters as `filters`, so only they hydrate.
   */
  type Props = {
    url: URL;
    state: RecordsState;
    listing: RecordCategoryPage;
    /** Recent holder changes in the same view; empty after the first page. */
    changes: RecordHolderChange[];
    prevHref: string | null;
    nextHref: string | null;
    filters?: Snippet;
  };
  let { url, state, listing, changes, prevHref, nextHref, filters }: Props = $props();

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
  // Chosen tags by name; a tag no listed category carries keeps its slug.
  const tagNames = $derived(new Map(listing.choices.tags.map((tag) => [tag.slug, tag.name])));
  const filtered = $derived(!isAnyDoorSize(state.size) || state.tags.length > 0);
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
      <ResultsToolbar count={m.recordsCategoryCount({ count: listing.total })} {sort} />
      <RecordCategoryTable
        categories={listing.items}
        criteria={CRITERION_COLUMNS.filter((criterion) => criterion in listing.choices.criteria)}
        caption={m.recordsTitle()}
      />
      <Pagination
        {prevHref}
        {nextHref}
        labels={{ nav: m.navPagination(), previous: m.commonPrevious(), next: m.commonNext() }}
      />
    {:else}
      <EmptyState icon={Trophy} title={m.recordsNoMatch()}>
        {#snippet actions()}
          {#if filtered}
            <Button href={go({ ...ANY_DOOR_SIZE, tag: null })}>{m.recordsClearFilters()}</Button>
          {/if}
        {/snippet}
      </EmptyState>
    {/if}
  </Layout>
</Layout>
