<script lang="ts">
  import PanelRight from "@lucide/svelte/icons/panel-right";
  import X from "@lucide/svelte/icons/x";
  import type { Snippet } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import { cn } from "@/ui/cn";
  import { triggerButtonProps, type OverlayTrigger } from "@/ui/overlays/props";

  /**
   * A sidebar beside the main content, such as filters or section navigation. It sits on
   * `side` once the layout is wide enough, measured on the layout itself, not the window.
   * `even` makes the two columns equal, for a sidebar as important as the content, such as a
   * live preview beside a form; the columns then wait for more room.
   *
   * When narrow, `collapse="stack"` puts the sidebar above the content, `"swap"` shows only the
   * content or only the sidebar, as `shown` says, such as a form and its preview behind a
   * toggle, and `"sheet"` hides it behind a `trigger` button, named `sidebarLabel` by default,
   * that opens it as a panel from the screen edge. The panel is a native popover, so it works
   * without JavaScript, closes on Escape or an outside click, and is the same markup as the
   * wide sidebar: its fields keep their ids and values. Give the sheet a `closeLabel`.
   */
  type Props = {
    sidebar: Snippet;
    children: Snippet;
    /** Names the sidebar landmark and titles the sheet. */
    sidebarLabel: string;
    side?: "start" | "end";
    even?: boolean;
    /** Keeps the wide sidebar in view while the content scrolls; `"under-bar"` clears a StickyBar. */
    sticky?: boolean | "under-bar";
    collapse?: "stack" | "swap" | "sheet";
    /** Which part a narrow `"swap"` layout shows. */
    shown?: "content" | "sidebar";
    trigger?: OverlayTrigger;
    closeLabel?: string;
    class?: string;
  };
  let {
    sidebar,
    children,
    sidebarLabel,
    side = "start",
    even = false,
    sticky = false,
    collapse = "stack",
    shown = "content",
    trigger,
    closeLabel = "",
    class: className,
  }: Props = $props();
  const id = $props.id();
  // Tailwind needs whole class names, so each breakpoint's set is spelled out.
  const columns = $derived(
    even
      ? "@5xl:grid-cols-2 @5xl:gap-8"
      : side === "start"
        ? "@3xl:grid-cols-[var(--container-sidebar)_minmax(0,1fr)] @3xl:gap-8"
        : "@3xl:grid-cols-[minmax(0,1fr)_var(--container-sidebar)] @3xl:gap-8",
  );
  const swapped = (part: "content" | "sidebar") =>
    collapse === "swap" && shown !== part && (even ? "@max-5xl:hidden" : "@max-3xl:hidden");
</script>

<div class={cn("@container min-w-0", className)}>
  <div class={cn("grid min-w-0 grid-cols-1 gap-6", columns)}>
    {#if collapse !== "swap"}{@render panel()}{/if}
    <div class={cn("min-w-0", swapped("content"))}>{@render children()}</div>
    {#if collapse === "swap"}{@render panel()}{/if}
  </div>
</div>

{#snippet panel()}
  <aside
    aria-label={sidebarLabel}
    class={cn(
      "min-w-0",
      even ? "@5xl:row-start-1" : "@3xl:row-start-1",
      side === "end"
        ? even
          ? "@5xl:col-start-2"
          : "@3xl:col-start-2"
        : even
          ? "@5xl:col-start-1"
          : "@3xl:col-start-1",
      sticky !== false &&
        (even
          ? "@5xl:sticky @5xl:self-start @5xl:overflow-y-auto @5xl:overscroll-contain"
          : "@3xl:sticky @3xl:self-start @3xl:overflow-y-auto @3xl:overscroll-contain"),
      sticky === "under-bar"
        ? "@3xl:top-16 @3xl:max-h-[calc(100dvh-5rem)]"
        : sticky && "@3xl:top-4 @3xl:max-h-[calc(100dvh-2rem)]",
      swapped("sidebar"),
    )}
  >
    {#if collapse === "sheet"}
      {@const button = trigger ?? { label: sidebarLabel }}
      <Button
        icon={PanelRight}
        {...triggerButtonProps(button)}
        class="@3xl:hidden"
        popovertarget={`${id}-sheet`}
        aria-controls={`${id}-sheet`}>{button.label}</Button
      >
      <!-- Follows its button directly, so browsers add no implicit aria-details. -->
      <div
        id={`${id}-sheet`}
        popover="auto"
        data-side={side}
        class={cn(
          "fixed inset-y-0 m-0 h-dvh max-h-none w-[calc(100%-3rem)] max-w-dialog-sm overflow-y-auto overscroll-contain",
          "border-line bg-surface-raised p-panel text-fg shadow-overlay backdrop:bg-overlay",
          side === "start"
            ? "start-0 end-auto rounded-e-lg border-e"
            : "start-auto end-0 rounded-s-lg border-s",
          "@3xl:popover-inline @3xl:block",
        )}
      >
        <div class="mb-4 flex items-center justify-between gap-4 @3xl:hidden">
          <p class="text-xl font-bold tracking-tight">{sidebarLabel}</p>
          <Button
            variant="quiet"
            iconOnly
            icon={X}
            label={closeLabel}
            popovertarget={`${id}-sheet`}
            popovertargetaction="hide"
          />
        </div>
        {@render sidebar()}
      </div>
    {:else}
      {@render sidebar()}
    {/if}
  </aside>
{/snippet}

<style>
  /*
   * The collapsed sheet slides in from its edge over a fading backdrop and leaves the same
   * way. `display` and `overlay` transition discretely to keep it in the top layer until it
   * is off screen. Only below the width where the sidebar shows inline (@3xl).
   */
  [popover] {
    --sheet-offset: 100%;
  }
  [popover][data-side="start"]:dir(ltr),
  [popover][data-side="end"]:dir(rtl) {
    --sheet-offset: -100%;
  }
  @media (prefers-reduced-motion: no-preference) {
    @container (width < 48rem) {
      [popover],
      [popover]::backdrop {
        transition-property: translate, opacity, display, overlay;
        transition-duration: var(--duration-normal);
        transition-timing-function: var(--ease-standard);
        transition-behavior: allow-discrete;
      }
      [popover]:not(:popover-open) {
        translate: var(--sheet-offset);
      }
      [popover]:not(:popover-open)::backdrop {
        opacity: 0;
      }
      @starting-style {
        [popover]:popover-open {
          translate: var(--sheet-offset);
        }
        [popover]:popover-open::backdrop {
          opacity: 0;
        }
      }
    }
  }
</style>
