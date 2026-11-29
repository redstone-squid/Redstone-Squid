<script lang="ts">
  import type { RecordCategoryChoices } from "@/generated/types.gen";
  import Layout from "@/ui/layout/Layout.svelte";
  import DoorSizeFilter from "./DoorSizeFilter.svelte";
  import type { RecordsState } from "./records-route";
  import TagFilter from "./TagFilter.svelte";

  /**
   * The records page's filters that need JavaScript to be at their best: door sizes for doors,
   * and tags. The page hydrates them as one island.
   */
  type Props = { url: URL; state: RecordsState; choices: RecordCategoryChoices };
  let { url, state, choices }: Props = $props();
</script>

<Layout pattern="stack" gap="sm">
  {#if state.kind === "door" && choices.door_sizes.length > 0}
    <DoorSizeFilter {url} size={state.size} counts={choices.door_sizes} />
  {/if}
  {#if choices.tags.length > 0 || state.tags.length > 0}
    <TagFilter {url} tags={state.tags} counts={choices.tags} />
  {/if}
</Layout>
