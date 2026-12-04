<script lang="ts">
  import type { Snippet } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import { cn } from "@/ui/cn";
  import { floatingPanelClass } from "./styles";
  import { triggerButtonProps, type OverlayTrigger } from "./props";

  /**
   * A short explanation behind a button, such as the "?" beside a field label. It is a native
   * popover, so it works without JavaScript: the trigger toggles it, and Escape or an outside
   * click closes it. Keep what it says nonessential; anything needed to act belongs inline.
   *
   * It renders only phrasing elements, so it can sit inside a `<legend>`, and `children` must
   * be phrasing content too.
   */
  type Props = {
    trigger: OverlayTrigger;
    /** Which trigger edge the panel lines up with. */
    align?: "start" | "end";
    children: Snippet;
  };
  let { trigger, align = "start", children }: Props = $props();
  const id = $props.id();
</script>

<span class="inline-flex">
  <Button {...triggerButtonProps(trigger)} popovertarget={id}>{trigger.label}</Button>
  <!-- The panel follows its button, so reading order needs no aria-details. -->
  <span
    {id}
    popover="auto"
    data-align={align}
    class={cn(
      floatingPanelClass,
      "w-max max-w-[min(22rem,calc(100vw-2rem))] p-3 font-normal not-open:opacity-0",
      align === "start" ? "dropdown-start" : "dropdown-end",
    )}>{@render children()}</span
  >
</span>
