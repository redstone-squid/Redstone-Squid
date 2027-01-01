<script lang="ts">
  import type { Snippet } from "svelte";

  /**
   * One row of a listing's `FilterRows`: a visible name, then the choices themselves. Names line
   * up in a column, or sit above the choices on phones. The controls carry their own accessible
   * names. Leave out `label` for controls that name themselves, such as
   * pills; they start at the left edge, a little apart.
   */
  type Props = { label?: string; children: Snippet };
  let { label, children }: Props = $props();
</script>

<div
  class={[
    "grid min-w-0 gap-x-4 gap-y-1",
    label === undefined ? "@xl:pt-2" : "@xl:grid-cols-[7rem_minmax(0,1fr)]",
  ]}
>
  {#if label !== undefined}
    <span class="text-sm font-medium text-fg-muted @xl:pt-2">{label}</span>
  {/if}
  <div class="flex min-w-0 flex-wrap items-center gap-2">{@render children()}</div>
</div>
