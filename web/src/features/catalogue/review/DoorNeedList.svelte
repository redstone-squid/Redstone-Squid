<script lang="ts">
  import BuildRow from "@/features/catalogue/builds/BuildRow.svelte";
  import type { MissingDoorFact, ReviewItem } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { buildEditRoute } from "@/navigation/builds";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";

  /** Expandable and tileable doors with the facts each one lacks; each links to its edit form. */
  let { items, label }: { items: ReviewItem[]; label: string } = $props();
  const NEEDS: Record<MissingDoorFact, () => string> = {
    tile: m.doorNeedTile,
    opening: m.doorNeedOpening,
    volume: m.doorNeedVolume,
    limits: m.doorNeedLimits,
  };
</script>

<List {label}>
  {#each items as { id, build, needs } (id)}
    {#if build}
      <BuildRow {build} missingFacts={(needs ?? []).map((need) => NEEDS[need]())}>
        <Text as="span" size="sm"
          ><Link href={buildEditRoute({ id: build.id }).href()}>{m.doorNeedEdit()}</Link></Text
        >
      </BuildRow>
    {/if}
  {/each}
</List>
