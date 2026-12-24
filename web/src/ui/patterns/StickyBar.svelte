<script lang="ts">
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";

  /**
   * A bar that stays at the top of the viewport while the content after it scrolls, for what a
   * long form needs at hand: a view switch at the `start`, and its state and main action at the
   * `end`. It wraps on narrow screens. It is shorter than `--spacing-header`, so anchors that
   * scroll by that margin land below it.
   */
  type Props = { start?: Snippet; end?: Snippet; fullBleed?: boolean; class?: string };
  let { start, end, fullBleed = false, class: className }: Props = $props();
</script>

<div
  data-wide={fullBleed || undefined}
  class={cn(
    "sticky top-0 z-sticky flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2 border-b border-line bg-surface py-2",
    fullBleed && "gap-x-1",
    className,
  )}
>
  {@render start?.()}
  <div
    class={cn(
      "ms-auto flex flex-wrap items-center gap-y-2",
      fullBleed ? "gap-x-1 @md:gap-x-3" : "gap-x-4",
    )}
  >
    {@render end?.()}
  </div>
</div>

<style>
  /* Extend both edges without widening the bar or introducing a scroll container. */
  [data-wide]::before {
    content: "";
    position: absolute;
    inset: 0;
    pointer-events: none;
    background: transparent;
    box-shadow: 0 0 0 100vmax var(--color-surface);
    clip-path: inset(0 -100vmax);
  }
  [data-wide] {
    border-image: linear-gradient(var(--color-line) 0 0) 0 0 1 / 0 0 1px / 0 100vmax;
  }
</style>
