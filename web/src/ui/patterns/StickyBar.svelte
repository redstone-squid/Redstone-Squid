<script lang="ts">
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";

  /**
   * A bar that stays at the top of the viewport while the content after it scrolls, for what a
   * long form needs at hand: a view switch at the `start`, and its state and main action at the
   * `end`. It wraps on narrow screens. It is shorter than `--spacing-header`, so anchors that
   * scroll by that margin land below it.
   */
  type Props = { start?: Snippet; end?: Snippet; class?: string };
  let { start, end, class: className }: Props = $props();
</script>

<div
  class={cn(
    "sticky top-0 z-sticky flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2 border-b border-line bg-surface py-2",
    className,
  )}
>
  {@render start?.()}
  <div class="ms-auto flex flex-wrap items-center gap-x-4 gap-y-2">{@render end?.()}</div>
</div>
