<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";

  /**
   * A toggle in a row of `FilterButton`s that shows or hides those marked `folded`, for the
   * filters most visits don't need. Put it after them, at the end of the row, so it never sits
   * between the pills it reveals.
   * It is a native `<details>`, so it works without JavaScript; `ontoggle` reports each change
   * once hydrated, such as to remember it.
   */
  type Props = {
    open?: boolean;
    labels: { more: string; fewer: string };
    ontoggle?: (open: boolean) => void;
  };
  let { open = false, labels, ontoggle }: Props = $props();
  const toggled = (event: Event & { currentTarget: HTMLDetailsElement }) =>
    ontoggle?.(event.currentTarget.open);
</script>

<!-- A static open attribute lets hydration keep a toggle made before the island loaded. -->
{#if open}
  <details data-filter-more class="group" open ontoggle={toggled}>{@render summary()}</details>
{:else}
  <details data-filter-more class="group" ontoggle={toggled}>{@render summary()}</details>
{/if}

{#snippet summary()}
  <summary
    class="relative flex min-h-control-sm cursor-pointer list-none items-center gap-1 rounded-full px-2 text-sm font-medium text-fg-muted hover:text-fg focus-visible:outline-3 focus-visible:outline-focus pointer-coarse:hit-area"
  >
    <span class="group-open:hidden">{labels.more}</span>
    <span class="hidden group-open:inline">{labels.fewer}</span>
    <ChevronDown
      class="size-4 shrink-0 transition-transform duration-fast group-open:rotate-180"
      aria-hidden="true"
    />
  </summary>
{/snippet}

<style>
  /* list-none hides the marker everywhere but Safari, which draws its own. */
  summary::-webkit-details-marker {
    display: none;
  }
</style>
