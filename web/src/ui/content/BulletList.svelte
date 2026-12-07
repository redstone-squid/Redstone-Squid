<script lang="ts">
  import { cn } from "@/ui/cn";

  /**
   * A short list of sentences in running text, such as what an action will change or the
   * steps to follow. `ordered` numbers them. Use `data/List` for rows of items.
   */
  type Props = { items: string[]; ordered?: boolean; class?: string };
  let { items, ordered = false, class: className }: Props = $props();
</script>

<svelte:element
  this={ordered ? "ol" : "ul"}
  class={cn("grid gap-1 ps-5 text-sm", ordered ? "list-decimal" : "list-disc", className)}
>
  {#each items as item, index (index)}<li>{item}</li>{/each}
</svelte:element>
