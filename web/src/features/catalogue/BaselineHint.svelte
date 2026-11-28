<script lang="ts">
  import type { BaselinePreferences } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Code from "@/ui/content/Code.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Chip from "@/ui/feedback/Chip.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { searchRoute, type SearchPageScope } from "./search-route";

  /**
   * Search matches names without the visitor's title preference, so this offers the
   * restriction filter for it and its negation. Each chip searches `query` with that filter
   * added. Shows nothing when the visitor has no preference.
   */
  type Props = {
    prefs: BaselinePreferences | undefined;
    url: URL;
    query?: string;
    scope?: SearchPageScope;
  };
  let { prefs, url, query = "", scope = "all" }: Props = $props();
  const option = $derived(prefs?.options.find((o) => o.id === (prefs.selection ?? prefs.default)));
  const filters = $derived.by(() => {
    if (option === undefined) return [];
    const filter = `restriction:${JSON.stringify(option.name)}`;
    return [
      { query: filter, label: option.name },
      { query: `NOT ${filter}`, label: option.opposite },
    ];
  });
  const href = (filter: string) =>
    searchRoute.at(url).link(searchRoute, {
      query: {
        q: query === "" ? filter : `${query} ${filter}`,
        scope: scope === "all" ? null : scope,
      },
    });
</script>

{#if option}
  <Layout pattern="stack" gap="xs">
    <Text size="sm" tone="muted">{m.baselineSearchHint({ opposite: option.opposite })}</Text>
    <Layout pattern="cluster" gap="xs">
      {#each filters as filter (filter.query)}
        <Chip href={href(filter.query)}>
          <Code>{filter.query}</Code>
          <span class="text-fg-muted">{filter.label}</span>
        </Chip>
      {/each}
    </Layout>
  </Layout>
{/if}
