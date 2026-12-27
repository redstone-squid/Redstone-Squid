<script lang="ts">
  import type { OpeningRegions } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildMention from "@/features/catalogue/builds/BuildMention.svelte";
  import { describeRegion } from "./door-regions";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * Who holds a smallest door record's category at each opening size, every size shown. The
   * size `current` names, as `5x5x1`, is marked as this record's. Doors
   * whose sources leave their sizes unclear are named below.
   */
  let { regions, current }: { regions: OpeningRegions; current?: string | null } = $props();
  const builds = $derived(new Map(regions.builds.map((build) => [build.id, build])));
  const unsettled = $derived(regions.unsettled ?? []);
</script>

{#snippet thisRecord()}{m.recordsRegionThisRecord()}{/snippet}

<Section title={m.recordsAcrossOpenings()}>
  <List>
    {#each regions.regions as region, index (index)}
      {@const { opening, limits } = describeRegion(region)}
      {@const holders = (region.resolution.holder_ids ?? []).flatMap((id) => builds.get(id) ?? [])}
      {@const here =
        (region.domain.steps ?? []).length === 0 && region.domain.origin.join("x") === current}
      <ListItem title={opening} density="compact" meta={here ? thisRecord : undefined}>
        {#if holders.length > 0}
          <RecordHolder {holders} />
        {:else}
          <Text size="sm" tone="muted">{m.recordsRegionNoHolder()}</Text>
        {/if}
        {#each limits as limit, line (line)}
          <Text size="sm" tone="muted">{limit}</Text>
        {/each}
      </ListItem>
    {/each}
  </List>
  {#if unsettled.length > 0}
    <Layout pattern="stack" gap="xs">
      <Text size="sm" tone="muted">{m.recordsRegionUnsettled({ count: unsettled.length })}</Text>
      {#each unsettled as build (build.id)}
        <BuildMention {build} />
      {/each}
    </Layout>
  {/if}
</Section>
