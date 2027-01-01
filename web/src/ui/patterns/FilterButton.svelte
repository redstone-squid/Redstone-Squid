<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import X from "@lucide/svelte/icons/x";
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";
  import { floatingPanelClass } from "@/ui/overlays/styles";

  /**
   * One filter of a listing as a pill showing its name and value, such as "Size 3×3", that
   * opens a panel to edit it, usually a `FilterPanel`; put the pills in a `FilterBar`, which
   * applies their changes. The panel is a native popover, so it works without JavaScript;
   * Escape or an outside click closes it. Keep popups such as a combobox's out of the panel:
   * a click in one outside it would close the panel.
   *
   * An `active` pill is highlighted, and `clearHref` adds a link that removes the filter. A
   * `muted` pill has nothing to offer right now; it still opens, so its panel can say why. A
   * `folded` pill shows only while a `FilterMore` beside it is open, or while it is active.
   * `onopen` runs when the panel opens, or on hydration if it already is, to load long lists.
   */
  type Props = {
    label: string;
    /** The current value; leave it out for a pill that only opens a panel, such as "More". */
    value?: string;
    active?: boolean;
    muted?: boolean;
    clearHref?: string;
    /** `clear` names the remove link; needed with `clearHref`. */
    labels?: { clear: string };
    /** Room for a grid or two columns of fields. */
    wide?: boolean;
    folded?: boolean;
    /**
     * `box` suits a named `FilterRow`. `segment` is the last choice of a `SegmentedControl`,
     * whose other choices replace it.
     */
    shape?: "pill" | "box" | "segment";
    onopen?: () => void;
    children: Snippet;
  };
  let {
    label,
    value,
    active = false,
    muted = false,
    clearHref,
    labels,
    wide = false,
    folded = false,
    shape = "pill",
    onopen,
    children,
  }: Props = $props();
  const id = $props.id();
  const clearable = $derived(active && clearHref !== undefined && labels !== undefined);
</script>

<div
  data-folded={folded && !active ? "" : undefined}
  class={cn(
    "inline-flex max-w-full min-w-0 items-center text-sm",
    shape === "segment"
      ? ["rounded-xs", active ? "forced-highlight bg-selected" : "text-fg-muted"]
      : [
          shape === "box" ? "rounded-sm border" : "rounded-full border",
          active
            ? "border-accent forced-highlight bg-accent-soft"
            : muted
              ? "border-dashed border-line-strong text-fg-muted"
              : "border-line-strong bg-surface",
        ],
  )}
>
  <button
    type="button"
    popovertarget={id}
    class={cn(
      "relative flex min-w-0 cursor-pointer items-center gap-1.5 ps-3 hover:text-fg pointer-coarse:hit-area",
      shape === "segment" ? "min-h-7.5 rounded-xs" : "min-h-control-sm",
      shape === "box" ? "rounded-sm" : shape === "pill" && "rounded-full",
      "focus-visible:outline-3 focus-visible:outline-focus",
      clearable ? "pe-1" : "pe-2.5",
    )}
  >
    <span class="font-medium whitespace-nowrap">{label}</span>
    {#if value !== undefined}
      <span class={cn("truncate", active ? "text-fg" : "text-fg-muted")}>{value}</span>
    {/if}
    {#if !clearable}<ChevronDown class="size-4 shrink-0 text-fg-muted" aria-hidden="true" />{/if}
  </button>
  <!-- The popover follows its button directly, so browsers add no implicit aria-details. -->
  <div
    {id}
    popover="auto"
    role="dialog"
    aria-label={label}
    ontoggle={(event) => {
      if (event.newState === "open") onopen?.();
    }}
    {@attach (panel: HTMLElement) => {
      if (panel.matches(":popover-open")) onopen?.();
    }}
    class={cn(
      floatingPanelClass,
      "dropdown-start max-h-[80vh] overflow-auto p-panel not-open:opacity-0",
      wide ? "w-[min(34rem,calc(100vw-2rem))]" : "w-[min(24rem,calc(100vw-2rem))]",
    )}
  >
    {@render children()}
  </div>
  {#if clearable}
    <a
      href={clearHref}
      aria-label={labels?.clear}
      title={labels?.clear}
      class="flex size-control-sm shrink-0 items-center justify-center rounded-full text-fg-muted hover:text-fg focus-visible:outline-3 focus-visible:outline-focus"
      ><X class="size-4" aria-hidden="true" /></a
    >
  {/if}
</div>

<style>
  /* Folded pills follow their row's FilterMore toggle, a sibling of theirs. */
  [data-folded] {
    display: none;
  }
  :global(:has(> [data-filter-more][open])) > [data-folded] {
    display: inline-flex;
  }
</style>
