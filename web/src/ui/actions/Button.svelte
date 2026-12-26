<script lang="ts">
  import { cn } from "@/ui/cn";
  import ButtonBase from "./ButtonBase.svelte";
  import type { ButtonBaseProps } from "./props";
  import { boxStyles, iconSizes, type BoxSize, type BoxVariant } from "./styles";

  /**
   * A command in a box, or with `href` a link styled as one. Use it for navigation that reads
   * as an action, such as "Submit a build"; use `Link` for navigation inside text,
   * `InlineButton` for a command there, and `IconButton` for an icon alone. `md` suits a form's
   * main actions, `sm` toolbars and the header, and `xs` actions repeated on list rows. A
   * region shows at most one bordered or filled button, the `primary` one if any; rarer actions
   * go in a More `Menu` or use `quiet`, so the main action stands out.
   *
   * `pending` keeps the button focusable but ignores clicks, shows a spinner, and announces
   * `pendingLabel`. `externalLabel` marks a link to another site as `Link` does.
   */
  type Props = ButtonBaseProps & { variant?: BoxVariant; size?: BoxSize; fullWidth?: boolean };
  let {
    variant = "secondary",
    size = "md",
    fullWidth = false,
    class: className,
    ...rest
  }: Props = $props();
  // Sizes below `md` are drawn smaller than a touch target; `hit-area` makes up the rest.
  const sizes: Record<BoxSize, string> = {
    md: "min-h-control gap-2 px-4 py-2",
    sm: "min-h-control-sm gap-2 px-3 py-1.5 pointer-coarse:hit-area",
    xs: "min-h-7 gap-1.5 px-2 py-0.5 pointer-coarse:hit-area",
  };
</script>

<ButtonBase
  class={cn(
    boxStyles({ variant }),
    "rounded-sm text-sm",
    sizes[size],
    fullWidth && "w-full",
    className,
  )}
  iconSize={iconSizes[size]}
  {...rest}
/>
