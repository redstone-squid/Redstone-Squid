<script lang="ts">
  import type { OpeningRegions } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { describeRegion } from "./door-regions";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * Who holds a smallest door record's category at each opening size. A few regions show
   * inline; longer partitions fold behind a count so the record stays the focus.
   */
  let { regions }: { regions: OpeningRegions } = $props();
  const INLINE_REGIONS = 3;
  const builds = $derived(new Map(regions.builds.map((build) => [build.id, build])));
</script>

{#snippet regionList()}
  <List>
    {#each regions.regions as region, index (index)}
      {@const { opening, limits } = describeRegion(region)}
      {@const holders = (region.resolution.holder_ids ?? []).flatMap((id) => builds.get(id) ?? [])}
      <ListItem title={opening} density="compact">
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
{/snippet}

<Section title={m.recordsAcrossOpenings()}>
  {#if regions.regions.length > INLINE_REGIONS}
    <Disclosure summary={m.recordsRegionCount({ count: regions.regions.length })}>
      {@render regionList()}
    </Disclosure>
  {:else}
    {@render regionList()}
  {/if}
</Section>
