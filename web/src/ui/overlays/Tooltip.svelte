<script lang="ts">
  import { Tooltip as Primitive } from "bits-ui";
  import type { Snippet } from "svelte";
  import { createAttachmentKey, type Attachment } from "svelte/attachments";
  import { cn } from "@/ui/cn";

  /**
   * A short label shown on hover or focus, such as the name of an icon-only button. Render the
   * trigger in `children` and spread the props it receives onto it. The tooltip is a visual aid
   * and needs JavaScript, so it repeats the trigger's accessible name and never adds to it.
   */
  type Props = {
    content: string;
    placement?: "top" | "bottom";
    children: Snippet<[Record<string, unknown>]>;
  };
  let { content, placement = "top", children }: Props = $props();

  // A native popover sits in the top layer, above anything portalled to the body, so a tooltip
  // on a trigger inside one renders into that popover instead.
  let host = $state<HTMLElement | string>("body");
  const findHost: Attachment<HTMLElement> = (trigger) => {
    host = trigger.closest<HTMLElement>("[popover]") ?? "body";
  };
  const hostKey = createAttachmentKey();
</script>

<Primitive.Provider delayDuration={400}>
  <Primitive.Root>
    <Primitive.Trigger>
      <!-- The content repeats the trigger's name, so it must not also become its description. -->
      {#snippet child({ props })}{@render children({
          ...props,
          "aria-describedby": undefined,
          [hostKey]: findHost,
        })}{/snippet}
    </Primitive.Trigger>
    <Primitive.Portal to={host}>
      <Primitive.Content
        side={placement}
        sideOffset={6}
        collisionPadding={8}
        role="tooltip"
        class={cn(
          "z-dropdown max-w-xs rounded-xs border border-transparent bg-fg px-2 py-1 text-xs text-surface shadow-overlay",
          "data-ending-style:opacity-0 motion-safe:transition-opacity motion-safe:duration-fast motion-safe:starting:opacity-0",
        )}>{content}</Primitive.Content
      >
    </Primitive.Portal>
  </Primitive.Root>
</Primitive.Provider>
