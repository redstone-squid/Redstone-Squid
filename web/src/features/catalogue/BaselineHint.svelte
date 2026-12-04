<script lang="ts">
  import CircleHelp from "@lucide/svelte/icons/circle-help";
  import type { BaselinePreferences } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Code from "@/ui/content/Code.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Chip from "@/ui/feedback/Chip.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Popover from "@/ui/overlays/Popover.svelte";
  import { searchRoute, type SearchPageScope } from "./search-route";

  /**
   * Search matches names without the visitor's title preference, so this offers the
   * restriction filter for it and its negation. Each chip searches `query` with that filter
   * added. Shows nothing when the visitor has no preference. Under the search box the
   * explanation hides behind a "?"; the help page passes `explain="inline"`.
   */
  type Props = {
    prefs: BaselinePreferences | undefined;
    url: URL;
    query?: string;
    scope?: SearchPageScope;
    explain?: "inline" | "popover";
  };
  let { prefs, url, query = "", scope = "all", explain = "popover" }: Props = $props();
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
  {@const explanation = m.baselineSearchHint({ opposite: option.opposite })}
  <Layout pattern="stack" gap="xs">
    {#if explain === "inline"}<Text size="sm" tone="muted">{explanation}</Text>{/if}
    <Layout pattern="cluster" gap="xs">
      {#each filters as filter (filter.query)}
        <Chip href={href(filter.query)}>
          <Code>{filter.query}</Code>
          <span class="text-fg-muted">{filter.label}</span>
        </Chip>
      {/each}
      {#if explain === "popover"}
        <Popover
          trigger={{
            label: m.baselineSearchHelp(),
            icon: CircleHelp,
            iconOnly: true,
            variant: "quiet",
            size: "sm",
          }}>{explanation}</Popover
        >
      {/if}
    </Layout>
  </Layout>
{/if}
