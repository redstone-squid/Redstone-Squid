<script lang="ts">
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import type { QueueRow } from "./waiting";

  /**
   * What waits in the review queue, each opening beside the list, with why it waits.
   */
  type Props = {
    items: QueueRow[];
    label: string;
    /** The item shown beside the list. */
    current?: string;
  };
  let { items, label, current }: Props = $props();
</script>

<div data-in-place>
  <List {label}>
    {#each items as item (item.id)}
      <ListItem
        density="compact"
        title={item.title}
        href={item.href}
        current={item.id === current}
        description={item.description}
      >
        {#snippet leading()}
          {#if item.build}<div class="w-16">
              <BuildPreview build={item.build} thumbnail="wide" class="rounded-xs" />
            </div>{/if}
        {/snippet}
        {#snippet meta()}<MetaList size="xs" items={item.meta} />{/snippet}
      </ListItem>
    {/each}
  </List>
</div>
