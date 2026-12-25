<script lang="ts">
  import CircleHelp from "@lucide/svelte/icons/circle-help";
  import type { BaselineRestriction } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Chip from "@/ui/feedback/Chip.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Popover from "@/ui/overlays/Popover.svelte";
  import { searchRoute, type SearchPageScope } from "./search-route";

  /**
   * Search matches names without the visitor's title preference, so this offers the
   * restriction filter for it and its negation. Each chip searches `query` with that filter
   * added. Shows nothing when the visitor has no preference.
   */
  type Props = {
    option: BaselineRestriction | null | undefined;
    url: URL;
    query?: string;
    scope?: SearchPageScope;
  };
  let { option, url, query = "", scope = "all" }: Props = $props();
  const filters = $derived.by(() => {
    if (!option) return [];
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
  <Layout pattern="cluster" gap="xs">
    {#each filters as filter (filter.query)}
      <Chip href={href(filter.query)}>{filter.label}</Chip>
    {/each}
    <Popover
      trigger={{
        label: m.baselineSearchHelp(),
        icon: CircleHelp,
        iconOnly: true,
        variant: "quiet",
        size: "sm",
      }}>{m.baselineSearchHint({ opposite: option.opposite })}</Popover
    >
  </Layout>
{/if}
