<script lang="ts">
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";
  import { floatingPanelClass } from "./styles";

  /**
   * A panel below a field that keeps focus while it is open, such as search results. It shows
   * for as long as it is rendered; the caller decides when, and handles Escape and focus. Its
   * anchor is the nearest `SearchBox` around it.
   */
  type Props = { children: Snippet };
  let { children }: Props = $props();
</script>

<!-- Focusable, so that a click between its links doesn't move focus out of the search. -->
<div
  popover="manual"
  tabindex="-1"
  class={cn(
    floatingPanelClass,
    "dropdown-start max-h-[70dvh] w-96 overflow-auto p-3 search-anchored focus-visible:outline-none",
  )}
  {@attach (panel: HTMLElement) => {
    panel.showPopover();
  }}
>
  {@render children()}
</div>
