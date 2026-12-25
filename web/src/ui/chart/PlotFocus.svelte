<script lang="ts">
  import type { Snippet } from "svelte";

  /**
   * Keyboard access to a hydrated plot: a focus target laid over the drawing, and a live
   * region announcing `children`, the text for the current `value`. Arrow keys step `value`
   * through the whole numbers from `min` to `max`, Home and End jump to either end, and Enter
   * follows `href`.
   *
   * With `onclear`, a value lasts only while the plot has focus: focusing picks `min`, and
   * Escape or leaving clears it.
   */
  type Props = {
    label: string;
    value: number | undefined;
    min?: number;
    max: number;
    /** Up and Down also step, for points that descend as they go right. */
    vertical?: boolean;
    href?: string;
    onmove: (value: number) => void;
    onclear?: () => void;
    children: Snippet;
  };
  let {
    label,
    value,
    min = 0,
    max,
    vertical = false,
    href,
    onmove,
    onclear,
    children,
  }: Props = $props();

  function onkeydown(event: KeyboardEvent) {
    const next = Math.min(max, value === undefined ? min : value + 1);
    const previous = Math.max(min, value === undefined ? min : value - 1);
    const moves: Record<string, number> = {
      ArrowRight: next,
      ArrowLeft: previous,
      ...(vertical && { ArrowDown: next, ArrowUp: previous }),
      Home: min,
      End: max,
    };
    const target = moves[event.key];
    if (target !== undefined) {
      event.preventDefault();
      onmove(target);
    } else if (event.key === "Enter" && href !== undefined) {
      location.assign(href);
    } else if (event.key === "Escape") {
      onclear?.();
    }
  }
</script>

<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
  tabindex="0"
  role="application"
  aria-label={label}
  class="pointer-events-none absolute inset-0 z-sticky rounded-sm"
  {onkeydown}
  onfocus={() => {
    if (onclear && value === undefined) onmove(min);
  }}
  onblur={onclear}
></div>
<p class="sr-only" role="status">{@render children()}</p>
