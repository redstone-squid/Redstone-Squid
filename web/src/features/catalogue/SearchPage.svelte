<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import SearchX from "@lucide/svelte/icons/search-x";
  import BuildRow from "./BuildRow.svelte";
  import RecordRow from "./RecordRow.svelte";
  import { metadataHref, recordHref } from "./presentation";
  import type { BaselineRestriction, SearchResultPage } from "@/generated/types.gen";
  import { searchFieldLabel } from "@/locales/vocabulary.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import ResultsView from "@/ui/patterns/ResultsView.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";
  import BaselineHint from "./BaselineHint.svelte";
  import { SEARCH_SCOPES, searchRoute, type SearchPageScope } from "./search-route";

  /**
   * The search page: the search box, scope tabs, and one page of ranked results. `results` is
   * null before the first search.
   */
  type Props = {
    url: URL;
    query: string;
    scope: SearchPageScope;
    results: SearchResultPage | null;
    prevHref: string | null;
    nextHref: string | null;
    baseline: BaselineRestriction | null | undefined;
  };
  let { url, query, scope, results, prevHref, nextHref, baseline }: Props = $props();

  const title = $derived(scope === "builds" ? m.navSearchBuilds() : m.searchTitle());
  const nav = $derived(searchRoute.at(url));
  const form = $derived(nav.form(["q"], { page: null }));
  const scopeLabels = {
    all: m.searchScopeAll,
    builds: m.navBuilds,
    records: m.navRecords,
  } satisfies Record<SearchPageScope, () => string>;
  // A tag, creator, or version hit is labelled with the field that filters by it. Showcase
  // tags are queried as `tag:`.
  const metadataKind = (kind: string) => searchFieldLabel(kind === "showcase" ? "tag" : kind);
  const tabs = $derived(
    SEARCH_SCOPES.map((value) => {
      const count = results?.counts?.[value];
      return {
        label: scopeLabels[value](),
        href: nav.update({ scope: value === "all" ? null : value, page: null }),
        current: value === scope,
        count: count == null ? undefined : m.searchCount({ count }),
      };
    }),
  );
</script>

<Layout pattern="stack" gap="lg">
  <PageHeader {title} />
  <Layout pattern="stack" gap="md">
    <SearchBox
      action={form.action}
      hidden={form.hidden}
      value={query}
      label={scope === "builds" ? m.navSearchBuilds() : m.navSearch()}
      submitLabel={m.navSearch()}
      clearLabel={m.navClearSearch()}
    />
    <BaselineHint option={baseline} {url} {query} {scope} />
  </Layout>
  {#if results}
    <Layout pattern="stack" gap="md">
      <Tabs label={m.searchScopes()} items={tabs} />
      {#if results.items.length > 0}
        <ResultsToolbar count={m.searchResultCount({ count: results.total })} />
      {/if}
      <ResultsView view="cards" status={results.items.length > 0 ? "ready" : "empty"}>
        {#snippet cards()}
          <List label={m.searchResults()}>
            {#each results.items as item ("build" in item ? `build:${item.build.id}` : "record" in item ? recordHref(item.record) : item.metadata.id)}
              {#if "build" in item}
                <BuildRow build={item.build} />
              {:else if "record" in item}
                <RecordRow record={item.record} />
              {:else}
                {@const kind = metadataKind(item.metadata.metadata_kind)}
                <ListItem
                  href={metadataHref(item.metadata)}
                  title={item.metadata.title}
                  description={item.metadata.description ?? undefined}
                >
                  {#if kind !== undefined}<Text size="xs" tone="muted">{kind}</Text>{/if}
                </ListItem>
              {/if}
            {/each}
          </List>
        {/snippet}
        {#snippet empty()}
          <EmptyState
            icon={SearchX}
            title={m.searchNoResults({ query })}
            description={m.searchNoResultsHint()}
          >
            {#snippet actions()}
              {#if scope !== "all"}
                <Button href={nav.update({ scope: null, page: null })}
                  >{m.searchEverything()}</Button
                >
              {/if}
            {/snippet}
          </EmptyState>
        {/snippet}
      </ResultsView>
      <Pagination
        {prevHref}
        {nextHref}
        labels={{ nav: m.navPagination(), previous: m.commonPrevious(), next: m.commonNext() }}
      />
    </Layout>
  {:else}
    <EmptyState
      size="page"
      icon={Search}
      title={m.searchStartTitle()}
      description={m.searchByFacts()}
    />
  {/if}
</Layout>
