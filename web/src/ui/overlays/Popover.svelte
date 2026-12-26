<script lang="ts">
  import type { Snippet } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import { cn } from "@/ui/cn";
  import { floatingPanelClass } from "./styles";
  import { triggerButtonProps, type OverlayTrigger } from "./props";

  /**
   * A short explanation behind a button, such as a status. For an (i) beside text use `InfoTip`. It is a native
   * popover, so it works without JavaScript: the trigger toggles it, and Escape or an outside
   * click closes it. Keep what it says nonessential; anything needed to act belongs inline.
   *
   * It renders only phrasing elements, so it can sit inside a `<legend>`, and `children` must
   * be phrasing content too. `panel` renders block elements instead, in a wider panel, for
   * content with headings and lists, such as recent notifications.
   */
  type Props = {
    /** A snippet renders a button of another kind, which must spread the props it receives. */
    trigger: OverlayTrigger | Snippet<[{ popovertarget: string }]>;
    /** Which trigger edge the panel lines up with. */
    align?: "start" | "end";
    panel?: boolean | "compact";
    children: Snippet;
  };
  let { trigger, align = "start", panel = false, children }: Props = $props();
  const id = $props.id();
  const isPanel = $derived(panel !== false);
</script>

<svelte:element this={isPanel ? "div" : "span"} class="inline-flex">
  {#if typeof trigger === "function"}{@render trigger({ popovertarget: id })}{:else}<Button
      {...triggerButtonProps(trigger)}
      popovertarget={id}><span class="truncate">{trigger.label}</span></Button
    >{/if}
  <!-- The panel follows its button, so reading order needs no aria-details. -->
  <svelte:element
    this={isPanel ? "div" : "span"}
    {id}
    popover="auto"
    data-align={align}
    class={cn(
      floatingPanelClass,
      "font-normal not-open:opacity-0",
      isPanel ? "max-h-[70dvh] overflow-auto p-2" : "w-max max-w-[min(22rem,calc(100vw-2rem))] p-3",
      align === "start" ? "dropdown-start" : "dropdown-end",
      isPanel && (panel === "compact" ? "w-64" : "w-96"),
    )}>{@render children()}</svelte:element
  >
</svelte:element>
