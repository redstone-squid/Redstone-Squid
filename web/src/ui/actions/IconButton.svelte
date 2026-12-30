<script lang="ts">
  import type { LucideIcon } from "@lucide/svelte";
  import { cn } from "@/ui/cn";
  import ButtonBase from "./ButtonBase.svelte";
  import type { ButtonBaseProps } from "./props";
  import { boxStyles, iconSizes, type BoxSize, type BoxVariant } from "./styles";

  /**
   * A `Button` that shows only an icon, named by `label`. `quiet` has no border and is round;
   * the others are square, to match the fields and buttons beside them. Hovering or focusing it
   * shows `label` as a tooltip.
   *
   * `iconClass` styles the icon, such as filling it. `badge` is a short count on the top end
   * corner, such as unread notifications; it is hidden from assistive technology, so say it in
   * `label`. An empty badge is hidden but kept, so a script can fill `[data-badge]` later.
   */
  type Props = Omit<ButtonBaseProps, "children" | "icon" | "iconEnd"> & {
    icon: LucideIcon;
    label: string;
    variant?: BoxVariant;
    size?: BoxSize;
    iconClass?: string;
    badge?: string;
  };
  let { variant = "secondary", size = "md", badge, class: className, ...rest }: Props = $props();
  // Sizes below `md` are drawn smaller than a touch target; `hit-area` makes up the rest.
  const sizes: Record<BoxSize, string> = {
    md: "size-control",
    sm: "size-control-sm pointer-coarse:hit-area",
    xs: "size-7 pointer-coarse:hit-area",
  };
</script>

<ButtonBase
  class={cn(
    boxStyles({ variant }),
    "shrink-0",
    variant === "quiet" ? "rounded-full" : "rounded-sm",
    sizes[size],
    className,
  )}
  iconSize={iconSizes[size]}
  data-tooltip={rest.label}
  {...rest}
  >{#if badge !== undefined}<span
      data-badge
      class="absolute -end-0.5 -top-0.5 min-w-5 rounded-full border-2 border-surface forced-highlight bg-accent px-1 text-center text-xs leading-4 font-semibold text-on-accent tabular-nums empty:hidden"
      aria-hidden="true">{badge}</span
    >{/if}</ButtonBase
>
