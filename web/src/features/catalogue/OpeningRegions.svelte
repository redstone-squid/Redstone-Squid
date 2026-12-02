<script lang="ts">
  import type { DoorRegionPage, DoorWinningRegion } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import { allTimeLabel, analysisNote, describeRegion } from "./door-regions";
  import { holderBuild } from "./presentation";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * Regional door competitions, each with the holder of every opening region. A few regions
   * show inline; longer partitions fold behind a count so the page stays scannable.
   */
  let { listing }: { listing: DoorRegionPage } = $props();
  const INLINE_REGIONS = 3;
  const holders = $derived(
    new Map(listing.holders.map((holder) => [holder.build_id, holderBuild(holder)])),
  );
</script>

{#snippet regionList(regions: DoorWinningRegion[])}
  <List>
    {#each regions as region, index (index)}
      {@const { opening, limits } = describeRegion(region)}
      {@const winners = (region.resolution.holder_ids ?? []).flatMap((id) => holders.get(id) ?? [])}
      <ListItem title={opening} density="compact">
        {#if winners.length > 0}
          <RecordHolder holders={winners} />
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

<List>
  {#each listing.items as entry (JSON.stringify(entry.query))}
    {@const regions = entry.published?.result?.regions ?? []}
    {@const note = analysisNote(entry.latest)}
    <!-- The listing always names its categories; the fallback only covers the shared type. -->
    <ListItem
      title={entry.category_name?.inline ?? m.recordsAcrossOpenings()}
      description={entry.version_label ?? allTimeLabel(entry.query)}
    >
      {#if note !== null}
        <Text size="sm" tone="muted">{note}</Text>
        {#if regions.length > 0}<Text size="sm" tone="muted">{m.recordsRegionPrevious()}</Text>{/if}
      {/if}
      {#if regions.length > INLINE_REGIONS}
        <Disclosure summary={m.recordsRegionCount({ count: regions.length })}>
          {@render regionList(regions)}
        </Disclosure>
      {:else if regions.length > 0}
        {@render regionList(regions)}
      {:else if note === null}
        <Text size="sm" tone="muted">{m.recordsRegionNoHolder()}</Text>
      {/if}
    </ListItem>
  {/each}
</List>
