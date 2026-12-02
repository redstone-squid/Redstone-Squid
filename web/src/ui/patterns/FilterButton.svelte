<script lang="ts">
  import { BitsConfig } from "bits-ui";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import X from "@lucide/svelte/icons/x";
  import type { Snippet } from "svelte";
  import { cn } from "@/ui/cn";
  import { floatingPanelClass } from "@/ui/overlays/styles";

  /**
   * One filter of a listing as a pill showing its name and value, such as "Size 3×3", that
   * opens a panel to edit it, usually a `FilterPanel`. Nothing applies until the panel's form
   * submits, so a visitor can change several fields for one page load. The panel is a native
   * popover, so it works without JavaScript; Escape or an outside click closes it.
   *
   * An `active` pill is highlighted, and `clearHref` adds a link that removes the filter.
   */
  type Props = {
    label: string;
    /** The current value; leave it out for a pill that only opens a panel, such as "More". */
    value?: string;
    active?: boolean;
    clearHref?: string;
    /** `clear` names the remove link; needed with `clearHref`. */
    labels?: { clear: string };
    /** Room for a grid or two columns of fields. */
    wide?: boolean;
    children: Snippet;
  };
  let { label, value, active = false, clearHref, labels, wide = false, children }: Props = $props();
  const id = $props.id();
  const clearable = $derived(active && clearHref !== undefined && labels !== undefined);
</script>

<div
  class={cn(
    "inline-flex max-w-full min-w-0 items-center rounded-full border text-sm",
    active ? "border-accent forced-highlight bg-accent-soft" : "border-line-strong bg-surface",
  )}
>
  <button
    type="button"
    popovertarget={id}
    class={cn(
      "flex min-h-control-sm min-w-0 cursor-pointer items-center gap-1.5 rounded-full ps-3 hover:text-fg",
      "focus-visible:outline-3 focus-visible:outline-focus",
      clearable ? "pe-1" : "pe-2.5",
    )}
  >
    <span class="font-semibold whitespace-nowrap">{label}</span>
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
    class={cn(
      floatingPanelClass,
      "dropdown-start max-h-[80vh] overflow-auto p-panel not-open:opacity-0",
      wide ? "w-[min(34rem,calc(100vw-2rem))]" : "w-[min(24rem,calc(100vw-2rem))]",
    )}
  >
    <!-- Portaled lists, such as a combobox's, stay inside the panel; clicking one outside it
         would count as an outside click and close the panel. -->
    <BitsConfig defaultPortalTo={`#${id}`}>{@render children()}</BitsConfig>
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
