<script lang="ts">
  import OpeningHint from "@/features/catalogue/builds/OpeningHint.svelte";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import { linkPreview } from "@/features/catalogue/links";
  import type { ReviewItem } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";

  /** Builds with disputed results in a Minecraft version; each opens its build to settle them. */
  let { items, label }: { items: ReviewItem[]; label: string } = $props();
</script>

<List {label}>
  {#each items as item (item.id)}
    <ListItem
      href={buildHref(Number(item.subject_id))}
      hoverCard={linkPreview.build(Number(item.subject_id))}
      description={m.reviewVersionPending({ version: item.description ?? "" })}
    >
      {#snippet title()}
        {#if item.build}<OpeningHint
            title={item.build.catalogue_name.inline}
            opening={item.build.catalogue_name.opening}
          />{:else}{m.submissionBuildNumber({ id: Number(item.subject_id) })}{/if}
      {/snippet}
    </ListItem>
  {/each}
</List>
