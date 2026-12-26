<script lang="ts">
  import { cn } from "@/ui/cn";
  import ButtonBase from "./ButtonBase.svelte";
  import type { ButtonBaseProps } from "./props";

  /**
   * A command that sits in text, such as "Retry" after an error, or a minor one under a field,
   * such as "Clear". It has no box, so it takes the size of the text around it and its edge
   * lines up with what is above it. Anything that needs more weight is a `Button`.
   */
  type Props = Omit<ButtonBaseProps, "iconEnd" | "externalLabel">;
  let { class: className, ...rest }: Props = $props();
</script>

<ButtonBase
  iconSize="size-[1.15em]"
  class={cn(
    "hit-area-text relative inline-flex cursor-pointer items-baseline gap-1 rounded-xs text-fg [&>svg]:self-center",
    "underline decoration-line-strong underline-offset-[0.2em] hover:not-disabled:not-aria-disabled:decoration-fg",
    "disabled:cursor-not-allowed disabled:text-fg-muted disabled:no-underline",
    "aria-disabled:cursor-not-allowed data-disabled:text-fg-muted data-disabled:no-underline",
    className,
  )}
  {...rest}
/>
