<script lang="ts">
  import type { ReviewItem } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { catalogueReference } from "@/locales/openings";
  import { submissionRoute } from "@/navigation/builds";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";

  /** Cases waiting on a staff reply; each opens its submission's conversation. */
  let { items, label }: { items: ReviewItem[]; label: string } = $props();
</script>

<List {label}>
  {#each items as item (item.id)}
    <ListItem
      title={item.build ? catalogueReference(item.build.catalogue_name) : item.subject_id}
      href={submissionRoute({ id: item.subject_id }).href()}
      description={item.description === "edit" ? m.reviewCaseEdit() : m.reviewCaseBuild()}
    />
  {/each}
</List>
