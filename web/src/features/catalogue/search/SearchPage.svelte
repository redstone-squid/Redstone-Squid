<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import SearchX from "@lucide/svelte/icons/search-x";
  import SearchResultRow from "./SearchResultRow.svelte";
  import { recordHref } from "@/features/catalogue/records/presentation";
  import type {
    ExpectedRestriction,
    SearchResultPage,
    SuggestionItem,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import List from "@/ui/data/List.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import ResultsToolbar from "@/ui/patterns/ResultsToolbar.svelte";
  import ResultsView from "@/ui/patterns/ResultsView.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BaselineHint from "./BaselineHint.svelte";
  import PeopleResults from "./PeopleResults.svelte";
  import { SEARCH_SCOPES, searchRoute, type SearchPageScope } from "./search-route";

  /**
   * The search page: the search box, scope tabs, matching `people` and one page of ranked results. `results` is
   * null before the first search or when the query needs correcting.
   */
  type Props = {
    url: URL;
    query: string;
    queryError?: string;
    scope: SearchPageScope;
    /** The record whose variants are listed, or empty for a whole search. */
    variants?: string;
    results: SearchResultPage | null;
    people?: SuggestionItem[];
    prevHref: string | null;
    nextHref: string | null;
    baseline: ExpectedRestriction | null | undefined;
  };
  let {
    url,
    query,
    queryError,
    scope,
    variants = "",
    results,
    people = [],
    prevHref,
    nextHref,
    baseline,
  }: Props = $props();

  const title = $derived(scope === "builds" ? m.navSearchBuilds() : m.searchTitle());
  const nav = $derived(searchRoute.at(url));
  const form = $derived(nav.form(["q"], { page: null, variants: null }));
  const scopeLabels = {
    all: m.searchScopeAll,
    builds: m.navBuilds,
    records: m.navRecords,
  } satisfies Record<SearchPageScope, () => string>;
  const tabs = $derived(
    SEARCH_SCOPES.map((value) => {
      const count = results?.counts?.[value];
      return {
        label: scopeLabels[value](),
        href: nav.update({ type: value === "all" ? null : value, page: null }),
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
      error={queryError}
      label={scope === "builds" ? m.navSearchBuilds() : m.navSearch()}
      submitLabel={m.navSearch()}
      clearLabel={m.navClearSearch()}
    />
    <BaselineHint option={baseline} {url} {query} {scope} />
  </Layout>
  {#if results}
    <Layout pattern="stack" gap="md" data-list>
      {#if variants === ""}
        <Tabs label={m.searchScopes()} items={tabs} />
      {:else}
        <Layout pattern="cluster" gap="sm">
          <Text>{m.searchVariantsOnly()}</Text>
          <Link href={nav.update({ variants: null, page: null })}>{m.searchVariantsBack()}</Link>
        </Layout>
      {/if}
      {#if people.length > 0}
        <Section title={m.searchPeople()}><PeopleResults {people} /></Section>
      {/if}
      {#if results.items.length > 0}
        <ResultsToolbar
          count={results.total_is_bounded
            ? m.searchResultCountAtLeast({ count: results.total })
            : m.searchResultCount({ count: results.total })}
        />
      {/if}
      {#if results.items.length > 0 || people.length === 0}
        <ResultsView view="cards" status={results.items.length > 0 ? "ready" : "empty"}>
          {#snippet cards()}
            <List label={m.searchResults()}>
              {#each results.items as item ("build" in item ? `build:${item.build.id}` : "record" in item ? recordHref(item.record) : "span" in item ? `span:${item.span.record_id}` : item.metadata.id)}
                <SearchResultRow hit={item} {query} />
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
                  <Button href={nav.update({ type: null, page: null })}
                    >{m.searchEverything()}</Button
                  >
                {/if}
              {/snippet}
            </EmptyState>
          {/snippet}
        </ResultsView>
      {/if}
      <Pagination
        {prevHref}
        {nextHref}
        labels={{ nav: m.navPagination(), previous: m.commonPrevious(), next: m.commonNext() }}
      />
    </Layout>
  {:else if queryError === undefined}
    <EmptyState
      size="page"
      icon={Search}
      title={m.searchStartTitle()}
      description={m.searchByFacts()}
    />
  {/if}
</Layout>
