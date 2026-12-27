<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import type { Snippet } from "svelte";

  /**
   * A listing's `FilterRow`s, inside a `FilterBar`, for filters with few enough choices to show them all. Phones fold
   * them behind a native `<details>` toggle, so the results stay near the top; `toggleLabel`
   * should say how many filters are active, since the folded rows can't.
   */
  type Props = {
    toggleLabel: string;
    /** Whether phones start with the rows unfolded, such as to show an error in one. */
    open?: boolean;
    children: Snippet;
  };
  let { toggleLabel, open = false, children }: Props = $props();
</script>

{#snippet summary()}
  <summary
    class="relative flex min-h-control-sm w-fit cursor-pointer list-none items-center gap-1.5 rounded-sm border border-line-strong bg-surface px-3 text-sm font-medium focus-visible:outline-3 focus-visible:outline-focus pointer-coarse:hit-area"
  >
    {toggleLabel}
    <ChevronDown
      class="size-4 shrink-0 text-fg-muted transition-transform duration-fast group-open:rotate-180"
      aria-hidden="true"
    />
  </summary>
{/snippet}

<!-- A static open attribute lets hydration keep a toggle made before the island loaded. -->
{#if open}
  <details class="group basis-full @xl:hidden" open>{@render summary()}</details>
{:else}
  <details class="group basis-full @xl:hidden">{@render summary()}</details>
{/if}
<div data-rows class="grid min-w-0 basis-full gap-3 @xl:gap-2">{@render children()}</div>

<style>
  /* list-none hides the marker everywhere but Safari, which draws its own. */
  summary::-webkit-details-marker {
    display: none;
  }
  @container (width < 36rem) {
    details:not([open]) + [data-rows] {
      display: none;
    }
  }
</style>
