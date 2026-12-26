<script lang="ts" module>
  import { cva, type VariantProps } from "class-variance-authority";

  const buttonStyles = cva(
    [
      "relative inline-flex cursor-pointer items-center justify-center gap-2 rounded-sm border",
      "no-underline transition-[background-color,border-color] duration-fast ease-standard",
      "active:not-disabled:not-aria-disabled:shadow-pressed",
      // Becoming disabled is instant: a fade reads as a flicker when a move disables a button.
      "disabled:cursor-not-allowed disabled:text-fg-muted disabled:transition-none",
      "aria-disabled:cursor-not-allowed",
      "data-disabled:text-fg-muted data-disabled:transition-none",
    ],
    {
      variants: {
        variant: {
          primary:
            "border-accent bg-accent font-semibold text-on-accent hover:not-disabled:not-aria-disabled:border-accent-hover hover:not-disabled:not-aria-disabled:bg-accent-hover disabled:border-line disabled:bg-surface-muted data-disabled:border-line data-disabled:bg-surface-muted",
          secondary:
            "border-line-strong bg-surface font-medium text-fg hover:not-disabled:not-aria-disabled:bg-surface-muted disabled:border-line disabled:bg-surface-muted data-disabled:border-line data-disabled:bg-surface-muted",
          quiet:
            "border-transparent bg-transparent font-medium text-fg hover:not-disabled:not-aria-disabled:bg-surface-muted",
          danger:
            "border-danger bg-danger font-semibold text-on-danger hover:not-disabled:not-aria-disabled:opacity-90 disabled:border-line disabled:bg-surface-muted data-disabled:border-line data-disabled:bg-surface-muted",
        },
        // Sizes below `md` are drawn smaller than a touch target; `hit-area` makes up the rest.
        size: {
          md: "min-h-control px-4 py-2 text-sm",
          sm: "min-h-control-sm px-3 py-1.5 text-sm pointer-coarse:hit-area",
          xs: "min-h-7 gap-1.5 px-2 py-0.5 text-sm pointer-coarse:hit-area",
        },
        iconOnly: { true: "aspect-square px-0 py-0", false: "" },
      },
      compoundVariants: [
        { iconOnly: true, size: "md", class: "w-control" },
        { iconOnly: true, size: "sm", class: "w-control-sm" },
        { iconOnly: true, size: "xs", class: "w-7" },
      ],
      defaultVariants: { variant: "secondary", size: "md", iconOnly: false },
    },
  );
  type ButtonVariants = Pick<VariantProps<typeof buttonStyles>, "variant" | "size">;
</script>

<script lang="ts">
  import { cn } from "@/ui/cn";
  import ButtonBase from "./ButtonBase.svelte";
  import type { ButtonBaseProps } from "./props";

  /**
   * A command in a box, or with `href` a link styled as one. Use it for navigation that reads
   * as an action, such as "Submit a build"; use `Link` for navigation inside text and
   * `InlineButton` for a command there. `md` suits a form's main actions, `sm` toolbars and the
   * header, and `xs` actions repeated on list rows. A region shows at most one bordered or
   * filled button, the `primary` one if any; rarer actions go in a More `Menu` or use `quiet`,
   * so the main action stands out.
   *
   * `pending` keeps the button focusable but ignores clicks, shows a spinner, and announces
   * `pendingLabel`. `iconOnly` hides the text and requires `label`, which becomes its name.
   * `externalLabel` marks a link to another site as `Link` does. `iconClass` styles the start
   * icon, such as filling it. `badge` is a short count on the top end corner, such as unread
   * notifications; it is hidden from assistive technology, so say it in `label`. An empty badge
   * is hidden but kept, so a script can fill `[data-badge]` later.
   */
  type Props = ButtonVariants &
    ButtonBaseProps & {
      iconClass?: string;
      iconOnly?: boolean;
      label?: string;
      fullWidth?: boolean;
      badge?: string;
    };
  let {
    variant,
    size = "md",
    iconOnly = false,
    label,
    fullWidth = false,
    badge,
    class: className,
    children,
    ...rest
  }: Props = $props();
  const classes = $derived(
    buttonStyles({
      variant,
      size,
      iconOnly,
      className: cn(fullWidth && "w-full", className),
    }),
  );
  const iconSize = $derived(
    size === "xs" ? "size-3.5" : size === "sm" ? "size-4" : "size-[1.125rem]",
  );
</script>

<ButtonBase class={classes} {iconSize} label={iconOnly ? label : undefined} {...rest}
  >{#if !iconOnly}{@render children?.()}{/if}{#if badge !== undefined}<span
      data-badge
      class="absolute -end-0.5 -top-0.5 min-w-5 rounded-full border-2 border-surface forced-highlight bg-accent px-1 text-center text-xs leading-4 font-semibold text-on-accent tabular-nums empty:hidden"
      aria-hidden="true">{badge}</span
    >{/if}</ButtonBase
>
